# =============================================================================
# FILE GUIDE — multi_elim_sim.py
# =============================================================================
#
# WHAT THIS FILE DOES (plain English):
#   This file RUNS a double- or triple-elimination tournament. It takes the
#   blank bracket "map" from multi_elim_bracket.py, places real teams into
#   opening slots, simulates games wave by wave, moves winners and losers
#   through the bracket, and crowns a champion.
#
# HOW A WAVE WORKS:
#   1. Look at the current wave (a batch of matches that can play together).
#   2. Figure out which teams belong in each match (from seeds, prior results,
#      or reseed pairings).
#   3. Schedule any games still needed for each series.
#   4. Simulate those games and record series wins.
#   5. When every match in the wave is decided, advance to the next wave.
#
# SPECIAL FEATURES:
#   • Play-in byes: top seeds skip round 1; they are re-paired with play-in
#     winners before round 2 (quarterfinals).
#   • Reseed each round: after a round ends, survivors are re-paired 1 vs N,
#     2 vs N-1 by remaining seed instead of following the fixed tree.
#   • Grand final reset (double elim): if the losers-bracket team wins GF-M1,
#     a second grand-final series (GF-M2) is played because the winners-
#     bracket team has not lost yet.
#   • Triple-elim finals (3+ finalists): game 1 = two teams with most losses;
#     game N = loser of prior + most-losses team that is not the prior winner;
#     when two remain they play each other (repeat until someone hits the
#     elimination loss limit). Pairing uses live loss_counts; each GF series
#     also snapshots entry losses for UI ("matters per game").
#   • Loss counting: in double elim you are out after 2 losses; triple elim
#     after 3 losses.
#
# MAIN ENTRY POINTS:
#   initialize_multi_elim_stage(db, stage)  — set up bracket and seeds
#   simulate_multi_elim_wave(db, stage)     — play one wave of games
#   sync_multi_elim_entry_statuses(db)      — repair team elimination status
#
# =============================================================================

"""Simulation driver for winners/losers multi-elimination brackets."""

from __future__ import annotations

# -----------------------------------------------------------------------------
# Imports
# -----------------------------------------------------------------------------

from datetime import date, timedelta
import math
import random
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import purge_games
from backend.game_venue import stamp_game_venue
from backend.models import Game, Team, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.sim.engine import simulate_game, simulate_games_batch
from backend.sim.multi_elim_bracket import (
    BracketBlueprint,
    BracketSlotDef,
    ParticipantSource,
    _schedule_waves_from_dependencies,
    blueprint_for_format,
    blueprint_to_config,
    independent_prefix_for_slot,
    is_grand_final_slot_key,
    load_blueprint_from_config,
    opening_seeds_by_bracket,
)
from backend.sim.playoff_bracket import (
    bracket_slot_sort_key,
    locked_bracket_pairings,
    play_in_quarterfinal_pairings,
    shuffle_entry_seeds,
    standard_bracket_pairings,
)
from backend.sim.bracket_seeding import (
    order_teams_for_reseed,
    parse_bracket_seeding_config,
    should_shuffle_multi_elim_first_round,
)
from backend.sim.series_home import home_team_id_for_series_game


# -----------------------------------------------------------------------------
# Play-In Configuration
# -----------------------------------------------------------------------------


def play_in_byes_count(config: dict | None) -> int:
    """Return configured play-in bye count, inferring from winners_seeds when missing.

    Play-in byes are how many top seeds skip winners round 1. For example,
    with 4 byes in a 16-team bracket, seeds 1-4 auto-advance and seeds 5-16
    play in winners round 1.

    Full split-entry (team_count == 2 * winners_seeds) gives every winners-side
    seed a W-R1 bye so losers-side seeds can open in L-R1 instead.

    Triple-elim three-band split (winners + middle + losers) likewise byes every
    winners seed so middle/losers openers can fill L1/L2 without W-R1 drops.
    """
    config = config or {}
    explicit = int(config.get("play_in_byes") or 0)
    if explicit > 0:
        return explicit
    winners_seeds = int(config.get("winners_seeds") or 0)
    team_count = int(config.get("team_count") or 0)
    if winners_seeds >= 2 and config.get("entry_by_finish"):
        middle_seeds = split_entry_middle_seeds(config)
        if middle_seeds > 0 and team_count >= winners_seeds + middle_seeds:
            return winners_seeds
        if team_count == winners_seeds * 2:
            return winners_seeds
        # SIM-367: asymmetric DE split (e.g. 4 winners + 2 losers in a 6-team field).
        if _is_asymmetric_double_elim_split(config, winners_seeds=winners_seeds, team_count=team_count):
            return winners_seeds
        if winners_seeds >= 8:
            return winners_seeds // 2
    return 0


def _infer_winners_seeds_from_entry_by_finish(config: dict) -> int:
    """Infer winners_seeds when authored maps exist but the key was omitted (SIM-367)."""
    ebf = {
        int(key): str(value).strip().lower()
        for key, value in (config.get("entry_by_finish") or {}).items()
    }
    if not ebf:
        return 0
    pool_ranks = config.get("entry_pool_ranks") or {}
    if pool_ranks:
        winners = [
            team_id
            for team_id, rank in pool_ranks.items()
            if ebf.get(int(rank), "winners") not in {"losers", "middle"}
        ]
        if winners:
            return len(winners)
    winner_ranks = sum(1 for path in ebf.values() if path not in {"losers", "middle"})
    non_winner_ranks = sum(1 for path in ebf.values() if path in {"losers", "middle"})
    mapped = winner_ranks + non_winner_ranks
    team_count = int(config.get("team_count") or 0)
    if winner_ranks > 0 and team_count > 0 and mapped > 0 and team_count % mapped == 0:
        return winner_ranks * (team_count // mapped)
    if non_winner_ranks > 0 and team_count > non_winner_ranks:
        return team_count - non_winner_ranks
    return winner_ranks


def split_entry_winners_seeds(config: dict | None) -> int:
    """Return winners-bracket seed count for split-entry configs, else 0.

    When winners_seeds is omitted but entry_by_finish maps ranks to losers/middle,
    infer the winners band so asymmetric splits (SIM-367 5th/6th → losers) still seat.
    """
    config = config or {}
    if not config.get("entry_by_finish"):
        return 0
    explicit = max(0, int(config.get("winners_seeds") or 0))
    if explicit > 0:
        return explicit
    return max(0, _infer_winners_seeds_from_entry_by_finish(config))


def split_entry_middle_seeds(config: dict | None) -> int:
    """Return middle-bracket (L1) seed count for TE three-band split-entry, else 0."""
    config = config or {}
    if not config.get("entry_by_finish"):
        return 0
    authored = max(0, int(config.get("middle_seeds") or 0))
    if authored > 0:
        return authored
    # Infer from authored paths when middle_seeds was omitted.
    paths = {
        str(value).strip().lower()
        for value in (config.get("entry_by_finish") or {}).values()
    }
    if "middle" not in paths:
        return 0
    return 0


def _entry_by_finish_has_middle(config: dict | None) -> bool:
    """True when entry_by_finish includes a middle (L1) path."""
    config = config or {}
    return any(
        str(value).strip().lower() == "middle"
        for value in (config.get("entry_by_finish") or {}).values()
    )


def _entry_by_finish_has_losers(config: dict | None) -> bool:
    """True when entry_by_finish includes a losers path."""
    config = config or {}
    return any(
        str(value).strip().lower() == "losers"
        for value in (config.get("entry_by_finish") or {}).values()
    )


def _is_asymmetric_double_elim_split(
    config: dict | None,
    *,
    winners_seeds: int | None = None,
    team_count: int | None = None,
) -> bool:
    """True for DE split-entry with fewer losers-band teams than a full 50/50 split.

    Example (SIM-367): team_count=6, winners_seeds=4, ranks 5–6 → losers.
    Excludes Euro-style play-in fields where play_in_byes is set below winners_seeds.
    """
    config = config or {}
    if _entry_by_finish_has_middle(config):
        return False
    if not _entry_by_finish_has_losers(config):
        return False
    ws = int(winners_seeds if winners_seeds is not None else split_entry_winners_seeds(config))
    tc = int(team_count if team_count is not None else (config.get("team_count") or 0))
    if ws <= 0 or tc <= ws or tc >= ws * 2:
        return False
    explicit_play_in = int(config.get("play_in_byes") or 0)
    if explicit_play_in > 0 and explicit_play_in != ws:
        return False
    return True


def ensure_play_in_config(config: dict[str, Any]) -> int:
    """Make sure play_in_byes is written into config if it can be inferred."""
    play_in_byes = play_in_byes_count(config)
    if play_in_byes > 0 and not config.get("play_in_byes"):
        config["play_in_byes"] = play_in_byes
    return play_in_byes


def _elimination_loss_limit(stage_format: str) -> int | None:
    """How many losses eliminate a team: 1 SE, 2 DE, 3 TE."""
    if stage_format == "single_elim":
        return 1
    if stage_format == "double_elim":
        return 2
    if stage_format == "triple_elim":
        return 3
    return None


def play_in_vacated_loser_slot(
    slot_key: str,
    config: dict | None,
    *,
    slot_teams: dict[str, list] | None = None,
) -> bool:
    """L-R1 slots fed only by winners-R1 bye matches never receive losers.

    When a top seed gets a bye in winners round 1, no loser drops into the
    paired losers-bracket slot. That L-R1 match is vacated and skipped.
    """
    play_in_byes = play_in_byes_count(config)
    if play_in_byes <= 0 or not slot_key.startswith("L-R1-M"):
        return False
    match_index = int(slot_key.rsplit("-M", 1)[1])
    if match_index > play_in_byes // 2:
        return False
    teams = (slot_teams or {}).get(slot_key)
    if teams and (teams[0] is not None or teams[1] is not None):
        return False
    return True


def _direct_source_live(source: ParticipantSource, blueprint: BracketBlueprint) -> bool:
    """True when a participant source can ever supply a team from the blueprint."""
    if source.kind == "none":
        return False
    if source.kind == "seed":
        return source.seed is not None
    if source.kind in {"winner", "loser"}:
        return bool(source.slot) and source.slot in blueprint.slots
    return False


def _slot_is_structurally_vacated(slot: BracketSlotDef, blueprint: BracketBlueprint) -> bool:
    """True when neither side of a slot has a live feeder in the blueprint."""
    return not any(_direct_source_live(source, blueprint) for source in (slot.source_a, slot.source_b))


def _slot_feed_capacity(slot: BracketSlotDef, blueprint: BracketBlueprint) -> int:
    """How many teams this slot can receive (0=vacated, 1=bye, 2=full match).

    Follows one level of vacated feeders so L2 slots fed by a vacant L2 prior
    round collapse to byes instead of waiting forever.
    """
    count = 0
    for source in (slot.source_a, slot.source_b):
        if not _direct_source_live(source, blueprint):
            continue
        if source.kind in {"winner", "loser"} and source.slot:
            feeder = blueprint.slots[source.slot]
            if _slot_is_structurally_vacated(feeder, blueprint):
                continue
        count += 1
    return count


def is_vacated_loser_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict | None = None,
    *,
    slot_teams: dict[str, list] | None = None,
) -> bool:
    """True when a losers-bracket slot will never be played (play-in or structural)."""
    if play_in_vacated_loser_slot(slot_key, config, slot_teams=slot_teams):
        return True
    slot = blueprint.slots.get(slot_key)
    if slot is None or not slot.tree.startswith("L"):
        return False
    if config is not None and is_full_split_vacated_drop_slot(slot_key, blueprint, config):
        return True
    return _slot_feed_capacity(slot, blueprint) == 0


def is_unused_grand_final_reset_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict | None = None,
) -> bool:
    """True when GF-M2 will never be played (winners-bracket champ already won GF-M1).

    Independent multi-bracket stages put every GF-M2 in the same wave. Brackets
    that do not need a reset must not block wave completion for brackets that do.
    """
    if not slot_key.endswith("GF-M2"):
        return False
    slot = blueprint.slots.get(slot_key)
    if slot is None or slot.tree != "GF":
        return False
    prefix = slot_key[: -len("GF-M2")]
    state = _me_state(config or {})
    reset_by_prefix = dict(state.get("grand_final_reset_needed_by_prefix") or {})
    if state.get("grand_final_reset_needed") and "" not in reset_by_prefix:
        reset_by_prefix[""] = True
    if reset_by_prefix.get(prefix):
        return False
    gf1_winner = (state.get("slot_winners") or {}).get(f"{prefix}GF-M1")
    if gf1_winner is None:
        return False
    wr_champion_id = (state.get("slot_winners") or {}).get(
        _winners_bracket_final_key(blueprint, prefix)
    )
    return wr_champion_id is not None and int(gf1_winner) == int(wr_champion_id)


def _gf_match_index(slot_key: str) -> int | None:
    """Return n for ``GF-Mn`` / ``B{k}-GF-Mn``, else None."""
    rest = slot_key[len(independent_prefix_for_slot(slot_key)) :]
    if not rest.startswith("GF-M"):
        return None
    try:
        return int(rest[4:])
    except ValueError:
        return None


def _triple_finals_snapshot(state: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Read-only per-prefix TE finals bucket (does not create empty entries)."""
    by_prefix = state.get("triple_finals_by_prefix") or {}
    if prefix in by_prefix:
        return by_prefix.get(prefix) or {}
    if prefix == "" and state.get("triple_finals_phase"):
        return {
            "phase": state.get("triple_finals_phase"),
            "w": state.get("triple_finals_w"),
            "m": state.get("triple_finals_m"),
            "l": state.get("triple_finals_l"),
            "challenger": state.get("triple_finals_challenger"),
            "next_slot": state.get("triple_finals_next_slot"),
            "advance_wave": state.get("triple_finals_advance_wave"),
        }
    return {}


def is_unused_triple_elim_gf_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict | None = None,
) -> bool:
    """True when a pre-created TE GF-M2+ slot will never be played for its prefix.

    Independent mini-brackets merge the same GF index into one wave. A prefix
    that already crowned (or queued a different GF series) must not block
    siblings still playing leftover GF-M4 / GF-M5.
    """
    match_index = _gf_match_index(slot_key)
    if match_index is None or match_index < 2:
        return False
    slot = blueprint.slots.get(slot_key)
    if slot is None or slot.tree != "GF":
        return False
    config = config or {}
    if blueprint.format == "double_elim" or config.get("me_format") == "double_elim":
        return False
    if blueprint.format != "triple_elim" and config.get("me_format") != "triple_elim":
        return False

    state = config.get("me_state") or {}
    if slot_key in (state.get("slot_winners") or {}):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key)
    has_both = bool(teams and teams[0] is not None and teams[1] is not None)
    if has_both:
        return False

    prefix = independent_prefix_for_slot(slot_key)
    snap = _triple_finals_snapshot(state, prefix)
    phase = snap.get("phase")
    next_slot = snap.get("next_slot")
    if phase == "complete":
        return True
    if next_slot == slot_key:
        return False

    last_played = 0
    for key in state.get("slot_winners") or {}:
        if independent_prefix_for_slot(key) != prefix:
            continue
        played = _gf_match_index(key)
        if played:
            last_played = max(last_played, played)
    next_idx = _gf_match_index(next_slot) if next_slot else None
    passed = max(last_played, next_idx or 0)
    # Pre-created later GF slots (e.g. B0-GF-M4) after this prefix already
    # queued/played an earlier series must not block a sibling still going.
    return bool(passed) and match_index > passed


def _prefix_has_triple_elim_champion(
    state: dict[str, Any],
    prefix: str,
    blueprint: BracketBlueprint,
) -> bool:
    """True when this mini-bracket already recorded a TE champion."""
    snap = _triple_finals_snapshot(state, prefix)
    if snap.get("phase") == "complete":
        return True
    champions = set(_champion_team_ids(state))
    if not champions:
        return False
    for key in ("w", "m", "l", "challenger"):
        value = snap.get(key)
        if value is not None and int(value) in champions and snap.get("phase") == "complete":
            return True
    return False


def is_skippable_grand_final_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict | None = None,
) -> bool:
    """True when a DE unused GF-M2 or TE leftover GF-M2+ should not block the wave."""
    return is_unused_grand_final_reset_slot(slot_key, blueprint, config) or is_unused_triple_elim_gf_slot(
        slot_key, blueprint, config
    )


# -----------------------------------------------------------------------------
# Series Length and Stage Date Helpers
# -----------------------------------------------------------------------------


def _round_series_length(config: dict | None, round_number: int, *, slot_key: str | None = None, tree: str | None = None) -> int:
    """Look up how many games make up a series for a round, slot, or tree."""
    config = config or {}
    if slot_key:
        by_slot = config.get("series_games_by_slot") or {}
        if slot_key in by_slot:
            return max(1, int(by_slot[slot_key]))
    if tree == "GF":
        return max(1, int(config.get("grand_final_games", config.get("default_games", 1))))
    for spec in config.get("rounds", []):
        if spec.get("round") == round_number:
            return max(1, int(spec.get("games", 1)))
    by_round = config.get("matchups_by_round") or {}
    if round_number in by_round:
        return max(1, int(by_round[round_number]))
    if str(round_number) in by_round:
        return max(1, int(by_round[str(round_number)]))
    return max(1, int(config.get("default_games", 1)))


def _slot_series_length(config: dict | None, slot: BracketSlotDef) -> int:
    """How many games in the series for a specific bracket slot."""
    return _round_series_length(config, slot.round, slot_key=slot.key, tree=slot.tree)


def _stage_date(stage: TournamentStage, round_number: int) -> date:
    """Pick a calendar date for games in this wave (one day per wave number)."""
    tournament = stage.tournament
    season = tournament.season if tournament is not None else date.today().year
    return date(season, 10, 1) + timedelta(days=round_number - 1)


# -----------------------------------------------------------------------------
# Stage Config and Runtime State
# -----------------------------------------------------------------------------


def _save_stage_config(stage: TournamentStage, config: dict[str, Any]) -> None:
    """Persist stage.config to the database, deep-copying mutable nested dicts."""
    copied = dict(config)
    if "series_wins" in copied:
        copied["series_wins"] = {slot: dict(wins) for slot, wins in copied["series_wins"].items()}
    if "me_state" in copied:
        copied["me_state"] = dict(copied["me_state"])
        copied["me_state"]["slot_teams"] = {
            key: list(value) for key, value in copied["me_state"].get("slot_teams", {}).items()
        }
        copied["me_state"]["slot_winners"] = dict(copied["me_state"].get("slot_winners", {}))
    stage.config = copied
    flag_modified(stage, "config")


def _reload_config_from_stage(stage: TournamentStage, config: dict[str, Any]) -> dict[str, Any]:
    """Refresh a caller's config dict from stage.config after a helper saved a copy.

    Helpers that call _save_stage_config replace stage.config with a deep copy.
    Only sync when stage.config is a different object than ``config`` (a save
    happened). Blind reloads after no-op helpers would wipe newer in-memory
    mutations that have not been saved yet.
    """
    saved = stage.config or {}
    if saved is config:
        return config
    # Copy first — never clear() while aliased to stage.config.
    snapshot = dict(saved)
    if "series_wins" in snapshot:
        snapshot["series_wins"] = {
            slot: dict(wins) for slot, wins in snapshot["series_wins"].items()
        }
    if "me_state" in snapshot:
        snapshot["me_state"] = dict(snapshot["me_state"])
        snapshot["me_state"]["slot_teams"] = {
            key: list(value)
            for key, value in snapshot["me_state"].get("slot_teams", {}).items()
        }
        snapshot["me_state"]["slot_winners"] = dict(
            snapshot["me_state"].get("slot_winners", {})
        )
    config.clear()
    config.update(snapshot)
    return config


def _apply_and_sync_config(
    stage: TournamentStage,
    config: dict[str, Any],
    apply,
) -> dict[str, Any]:
    """Run a config helper and sync caller config only if the helper saved."""
    before = stage.config
    apply()
    if stage.config is not before:
        _reload_config_from_stage(stage, config)
    return config


def _me_state(config: dict[str, Any]) -> dict[str, Any]:
    """Get or create the me_state dict that tracks live bracket progress."""
    state = config.setdefault("me_state", {})
    state.setdefault("current_wave_index", 0)
    state.setdefault("slot_teams", {})
    state.setdefault("slot_winners", {})
    state.setdefault("champion_team_id", None)
    state.setdefault("champion_team_ids", [])
    state.setdefault("grand_final_reset_needed", False)
    state.setdefault("grand_final_reset_needed_by_prefix", {})
    return state


def _independent_bracket_prefixes(config: dict[str, Any]) -> list[str]:
    """Return slot prefixes for independent mini-brackets, or a single empty prefix."""
    count = int(config.get("independent_bracket_count") or 0)
    if count <= 1:
        return [""]
    return [f"B{index}-" for index in range(count)]


def advance_wb_and_lb_enabled(config: dict[str, Any] | None) -> bool:
    """True when WB final + LB final winners both advance (no grand finals)."""
    config = config or {}
    return bool(config.get("no_grand_finals") or config.get("advance_wb_and_lb"))


def _expected_champion_count(config: dict[str, Any]) -> int:
    """How many bracket champions this stage should record before completing."""
    bracket_count = len(_independent_bracket_prefixes(config))
    if advance_wb_and_lb_enabled(config):
        return bracket_count * 2
    return bracket_count


def _force_fixed_tree_for_independent_brackets(stage: TournamentStage, config: dict[str, Any]) -> bool:
    """Independent mini-brackets must use the fixed tree — never cross-bracket reseed.

    Live WC Stage 3 previously stuck at wave 1 because ``reseed_each_round=True``
    waits for winners/losers reseed, while slot-key helpers only matched unprefixed
    ``W-R…`` keys and never marked rounds reseeded.
    """
    if int(config.get("independent_bracket_count") or 0) <= 1:
        return False
    seeding = dict(config.get("seeding") or {})
    if seeding.get("reseed_each_round") is False:
        return False
    seeding["reseed_each_round"] = False
    config["seeding"] = seeding
    _save_stage_config(stage, config)
    return True


def _effective_reseed_each_round(config: dict[str, Any]) -> bool:
    """Whether winner/loser reseed helpers should run for this stage config."""
    if int(config.get("independent_bracket_count") or 0) > 1:
        return False
    return parse_bracket_seeding_config(config).reseed_each_round


def _champion_team_ids(state: dict[str, Any]) -> list[int]:
    """Normalized list of bracket champions (supports single- and multi-bracket)."""
    ids: list[int] = []
    for value in state.get("champion_team_ids") or []:
        if value is not None and int(value) not in ids:
            ids.append(int(value))
    single = state.get("champion_team_id")
    if single is not None and int(single) not in ids:
        ids.append(int(single))
    return ids


def _record_bracket_champion(state: dict[str, Any], team_id: int) -> None:
    """Record a champion without clearing prior independent-bracket winners."""
    champions = _champion_team_ids(state)
    if int(team_id) not in champions:
        champions.append(int(team_id))
    state["champion_team_ids"] = champions
    state["champion_team_id"] = champions[0] if len(champions) == 1 else None


def _expected_independent_blueprint(config: dict[str, Any], stage_format: str, team_count: int) -> BracketBlueprint:
    """Build the blueprint implied by stage config (allocation mode included)."""
    independent_bracket_count = int(config.get("independent_bracket_count") or 0) or None
    teams_per_bracket = int(config.get("teams_per_bracket") or 0) or None
    opening_seed_allocation = config.get("opening_seed_allocation")
    return blueprint_for_format(
        stage_format,
        team_count,
        independent_bracket_count=independent_bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        no_grand_finals=advance_wb_and_lb_enabled(config),
    )


def _stored_blueprint_matches_expected(
    config: dict[str, Any],
    expected: BracketBlueprint,
) -> bool:
    """True when saved me_slots opening seeds match the expected independent layout."""
    if int(config.get("me_team_count") or 0) != expected.team_count:
        return False
    stored_gf = list(config.get("me_grand_final_slots") or [])
    if list(expected.grand_final_slots) != stored_gf:
        return False
    expected_has_gf = any("GF-" in key for key in expected.slots)
    stored_has_gf = any("GF-" in key for key in (config.get("me_slots") or {}))
    if expected_has_gf != stored_has_gf:
        return False
    if not config.get("independent_bracket_count"):
        return True
    stored = load_blueprint_from_config(config)
    return opening_seeds_by_bracket(stored) == opening_seeds_by_bracket(expected)


def ensure_multi_elim_config(db: Session, stage: TournamentStage) -> BracketBlueprint:
    """Ensure the stage has a bracket blueprint; build one if missing.

    Loads an existing blueprint from config when present, otherwise generates
    one from the stage format and team count, then saves it.
    """
    config = stage.config or {}
    previous_play_in = config.get("play_in_byes")
    ensure_play_in_config(config)
    if config.get("play_in_byes") != previous_play_in:
        _save_stage_config(stage, config)

    team_count = int(config.get("team_count") or 0)
    independent_bracket_count = int(config.get("independent_bracket_count") or 0) or None
    teams_per_bracket = int(config.get("teams_per_bracket") or 0) or None
    opening_seed_allocation = config.get("opening_seed_allocation")
    no_grand_finals = advance_wb_and_lb_enabled(config)
    if config.get("me_slots") and config.get("me_waves"):
        if _legacy_triple_elim_gf_needs_migration(config, stage.format):
            _migrate_triple_elim_grand_final_slots(stage, config)
            config = stage.config or {}
        if stage.format == "triple_elim" and repair_triple_elim_waves_if_needed(stage, config):
            config = stage.config or {}
        if team_count > 0:
            expected = _expected_independent_blueprint(config, stage.format, team_count)
            if _stored_blueprint_matches_expected(config, expected):
                return load_blueprint_from_config(config)
        else:
            return load_blueprint_from_config(config)

    if team_count <= 0:
        entries = db.scalars(
            select(TournamentEntry).where(
                and_(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "active")
            )
        ).all()
        team_count = len(entries)
    blueprint = blueprint_for_format(
        stage.format,
        team_count,
        independent_bracket_count=independent_bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        no_grand_finals=no_grand_finals,
    )
    merged = {**config, **blueprint_to_config(blueprint)}
    # Preserve live bracket progress when only regenerating missing blueprint keys.
    # Empty me_state ({}) is falsy — do not clobber a real in-progress state, but
    # also do not keep a blank dict from blocking the fresh blueprint default.
    prior_state = config.get("me_state") or {}
    if prior_state.get("seeded") or prior_state.get("slot_winners") or prior_state.get("slot_teams"):
        merged["me_state"] = prior_state
    if config.get("series_wins"):
        merged["series_wins"] = config["series_wins"]
    if config.get("loss_counts"):
        merged["loss_counts"] = config["loss_counts"]
    _save_stage_config(stage, merged)
    return blueprint


def _legacy_triple_elim_gf_needs_migration(config: dict[str, Any], stage_format: str) -> bool:
    """True when saved triple-elim GF-M1 is still wired as W champ vs L1 champ."""
    if stage_format != "triple_elim":
        return False
    me_slots = config.get("me_slots") or {}
    prefixes = _independent_bracket_prefixes(config)
    gf_m1_keys = [f"{prefix}GF-M1" for prefix in prefixes]
    # Discover prefixed openers even if independent_bracket_count was missing.
    for key in me_slots:
        if _gf_match_index(key) == 1 and key not in gf_m1_keys:
            gf_m1_keys.append(key)

    for key in gf_m1_keys:
        gf1 = me_slots.get(key) or {}
        source_a = gf1.get("source_a") or {}
        source_b = gf1.get("source_b") or {}
        feeders = {source_a.get("slot"), source_b.get("slot")}
        for feeder in feeders:
            if not isinstance(feeder, str):
                continue
            rest = feeder[len(independent_prefix_for_slot(feeder)) :]
            if rest.startswith("W-R") and rest.endswith("-M1"):
                return True

    gf_slots = list(config.get("me_grand_final_slots") or [])
    if gf_slots == ["GF-M1"]:
        return True
    expected_m1_only = {f"{prefix}GF-M1" for prefix in prefixes}
    if expected_m1_only and set(gf_slots) == expected_m1_only:
        return True
    return False


def _rebuild_multi_elim_waves_from_slots(config: dict[str, Any]) -> list[list[str]]:
    """Reschedule waves from the full slot map (keeps non-GF slots co-scheduled with GF)."""
    blueprint = load_blueprint_from_config(config)
    waves = _schedule_waves_from_dependencies(blueprint.slots)
    config["me_waves"] = waves
    me_slots = dict(config.get("me_slots") or {})
    for wave_index, wave in enumerate(waves, start=1):
        for slot_key in wave:
            payload = me_slots.get(slot_key)
            if isinstance(payload, dict):
                payload = dict(payload)
                payload["wave"] = wave_index
                me_slots[slot_key] = payload
    config["me_slots"] = me_slots
    return waves


def _multi_elim_waves_missing_slots(config: dict[str, Any]) -> bool:
    """True when me_slots contains keys that never appear in me_waves (migration bug)."""
    me_slots = config.get("me_slots") or {}
    if not me_slots:
        return False
    waved = {slot_key for wave in (config.get("me_waves") or []) for slot_key in wave}
    return any(slot_key not in waved for slot_key in me_slots)


def repair_triple_elim_waves_if_needed(
    stage: TournamentStage,
    config: dict[str, Any],
) -> bool:
    """Rebuild TE waves when a prior GF migration dropped non-GF slots (e.g. L2 finals).

    Legacy W-vs-L1 saves often scheduled ``L2-R2-M1`` in the same wave as ``GF-M1``.
    Stripping whole GF waves then appending fresh GF-only waves orphaned L2 finals,
    so the sim froze on empty GF-M1 after Winner / Middle Finals.
    """
    if stage.format != "triple_elim":
        return False
    if not _multi_elim_waves_missing_slots(config):
        return False
    _rebuild_multi_elim_waves_from_slots(config)
    state = _me_state(config)
    waves = config.get("me_waves") or []
    slot_winners = state.get("slot_winners") or {}
    # Rewind to the earliest wave that still needs to play.
    for index, wave in enumerate(waves):
        for slot_key in wave:
            if slot_key in slot_winners:
                continue
            if is_unused_triple_elim_gf_slot(slot_key, load_blueprint_from_config(config), config):
                continue
            state["current_wave_index"] = index
            _save_stage_config(stage, config)
            return True
    _save_stage_config(stage, config)
    return True


def _migrate_triple_elim_grand_final_slots(stage: TournamentStage, config: dict[str, Any]) -> None:
    """Rewrite GF slot wiring to M-vs-L opener plus runtime GF-M2..M5 series."""
    team_count = int(config.get("team_count") or config.get("me_team_count") or 4)
    independent_bracket_count = int(config.get("independent_bracket_count") or 0) or None
    teams_per_bracket = int(config.get("teams_per_bracket") or 0) or None
    opening_seed_allocation = config.get("opening_seed_allocation")
    fresh = blueprint_to_config(
        blueprint_for_format(
            "triple_elim",
            team_count,
            independent_bracket_count=independent_bracket_count,
            teams_per_bracket=teams_per_bracket,
            opening_seed_allocation=opening_seed_allocation,
        )
    )
    me_slots = dict(config.get("me_slots") or {})
    fresh_slots = fresh.get("me_slots") or {}
    for key, payload in fresh_slots.items():
        if is_grand_final_slot_key(key):
            me_slots[key] = payload
    # Drop stale unprefixed GF keys after an independent rebuild.
    if independent_bracket_count and independent_bracket_count > 1:
        for key in list(me_slots):
            if is_grand_final_slot_key(key) and key not in fresh_slots:
                me_slots.pop(key, None)
    config["me_slots"] = me_slots
    config["me_grand_final_slots"] = list(fresh.get("me_grand_final_slots") or [])
    # Rebuild from the full slot map. Do NOT strip waves that mix GF with L2
    # finals — that orphans L2-R2 and freezes on empty GF-M1 (SIM-277 UAT).
    _rebuild_multi_elim_waves_from_slots(config)
    config["me_format"] = "triple_elim"
    _save_stage_config(stage, config)


# -----------------------------------------------------------------------------
# Entry and Seeding
# -----------------------------------------------------------------------------


def _bracket_stage_entries(db: Session, stage: TournamentStage) -> list[TournamentEntry]:
    """Return tournament entries that should participate in bracket seeding.

    Before any games exist, non-withdrawn entries count. After games start,
    only active entries are used.
    """
    entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    game_count = db.scalar(
        select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)
    ) or 0
    if game_count == 0:
        return [entry for entry in entries if entry.status not in {"withdrawn"}]
    return [entry for entry in entries if entry.status == "active"]


def seed_multi_elim_entries(db: Session, stage: TournamentStage, blueprint: BracketBlueprint) -> None:
    """Place teams into round-1 seed slots based on tournament entry seeds.

    Runs once per stage. Optionally shuffles first-round seeds when configured.

    Split-entry (winners_seeds + entry_by_finish): seeds 1..winners_seeds fill
    winners R1 (opposing losers-band seeds left empty so they bye), and seeds
    above winners_seeds open in losers R1 already carrying one loss.
    """
    config = stage.config or {}
    state = _me_state(config)
    slot_teams = state.get("slot_teams") or {}
    has_placed_teams = any(
        any(team_id is not None for team_id in (pair or []))
        for pair in slot_teams.values()
        if isinstance(pair, (list, tuple))
    )
    if state.get("seeded") and has_placed_teams:
        return
    if state.get("seeded") and not has_placed_teams:
        # Plain: empty DE marked seeded before entries arrived — allow a real seed pass.
        state["seeded"] = False

    entries = _bracket_stage_entries(db, stage)
    if config.get("random_first_round") or should_shuffle_multi_elim_first_round(config):
        rng = random.Random(stage.tournament_id * 1000 + stage.id)
        shuffle_entry_seeds(entries, rng=rng)
    seed_to_team = {
        entry.seed or index + 1: entry.team_id
        for index, entry in enumerate(sorted(entries, key=lambda row: row.seed or 999))
    }
    winners_seeds = split_entry_winners_seeds(config)
    if winners_seeds > 0 and int(config.get("winners_seeds") or 0) != winners_seeds:
        # Persist inferred band so later waves / UI see the same split cutoff.
        config["winners_seeds"] = winners_seeds
    full_split = _is_full_split_entry(config)

    for slot in blueprint.slots.values():
        if slot.source_a.kind == "seed" and slot.source_a.seed is not None:
            seed = slot.source_a.seed
            if full_split and winners_seeds and seed > winners_seeds:
                continue
            team_id = seed_to_team.get(seed)
            if team_id is not None:
                state["slot_teams"].setdefault(slot.key, [None, None])[0] = team_id
        if slot.source_b.kind == "seed" and slot.source_b.seed is not None:
            seed = slot.source_b.seed
            if full_split and winners_seeds and seed > winners_seeds:
                continue
            team_id = seed_to_team.get(seed)
            if team_id is not None:
                state["slot_teams"].setdefault(slot.key, [None, None])[1] = team_id

    if full_split and winners_seeds > 0:
        _seed_split_entry_losers_r1(
            blueprint,
            config,
            state,
            seed_to_team=seed_to_team,
            winners_seeds=winners_seeds,
        )

    state["seeded"] = bool(seed_to_team)
    _save_stage_config(stage, config)


def _place_split_entry_band(
    blueprint: BracketBlueprint,
    state: dict[str, Any],
    config: dict[str, Any],
    *,
    tree: str,
    team_ids: list[int],
    opening_losses: int,
) -> bool:
    """Seat a split-entry band into tree R1 (paired 1vN, or one-per-slot byes)."""
    if not team_ids:
        return False
    slots = _sorted_tree_round_slots(blueprint, tree, 1)
    if not slots:
        return False

    slot_teams = state.setdefault("slot_teams", {})
    if len(team_ids) == len(slots) * 2:
        # NCAA slot order so fixed-tree (reseed off) keeps top seeds in opposite halves.
        from backend.sim.playoff_bracket import ncaa_bracket_seed_order

        order = ncaa_bracket_seed_order(len(team_ids))
        ordered_ids = [team_ids[seed - 1] for seed in order]
        for index, slot_key in enumerate(slots):
            pair_start = index * 2
            slot_teams[slot_key] = [ordered_ids[pair_start], ordered_ids[pair_start + 1]]
    elif 0 < len(team_ids) <= len(slots):
        # Asymmetric bands (SIM-367 4+2): one opener per slot as a bye.
        for slot_key, team_id in zip(slots, team_ids):
            slot_teams[slot_key] = [team_id, None]
    else:
        return False

    loss_counts = config.setdefault("loss_counts", {})
    for team_id in team_ids:
        loss_counts[str(team_id)] = max(int(loss_counts.get(str(team_id), 0)), opening_losses)

    reseeded = set(state.get("losers_reseeded_rounds") or [])
    reseeded.add(_losers_round_reseed_key(tree, 1))
    state["losers_reseeded_rounds"] = sorted(reseeded)
    return True


def _seat_oversized_losers_play_in(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    team_ids: list[int],
    opening_losses: int,
) -> bool:
    """Open a losers band that cannot fit in L2 round 1.

    A 32-team triple-elim L2 opens with 4 matches. Sixteen third- and
    fourth-place clubs need 8 opening series, so they play a losers play-in
    (L2-R0) and the winners enter L2-R1. Middle-bracket byes do not drop a
    loser into that round.
    """
    if len(team_ids) < 2 or len(team_ids) % 2:
        return False
    l2_r1 = _sorted_tree_round_slots(blueprint, "L2", 1)
    if not l2_r1:
        return False
    if len(team_ids) <= len(l2_r1) or len(team_ids) == len(l2_r1) * 2:
        return False

    match_count = len(team_ids) // 2
    if len(l2_r1) * 2 != match_count:
        return False

    from backend.sim.playoff_bracket import ncaa_bracket_seed_order

    order = ncaa_bracket_seed_order(len(team_ids))
    ordered_ids = [team_ids[seed - 1] for seed in order]
    slot_teams = state.setdefault("slot_teams", {})
    me_slots = dict(config.get("me_slots") or {})
    play_in_keys: list[str] = []
    for index in range(match_count):
        slot_key = f"L2-R0-M{index + 1}"
        play_in_keys.append(slot_key)
        pair = [ordered_ids[index * 2], ordered_ids[index * 2 + 1]]
        slot_teams[slot_key] = pair
        me_slots[slot_key] = {
            "tree": "L2",
            "round": 0,
            "match": index + 1,
            "wave": 1,
            "source_a": {"kind": "none", "slot": None, "seed": None},
            "source_b": {"kind": "none", "slot": None, "seed": None},
            "loser_to": None,
        }
        blueprint.slots[slot_key] = BracketSlotDef(
            key=slot_key,
            tree="L2",
            round=0,
            match=index + 1,
            wave=1,
            source_a=ParticipantSource("none"),
            source_b=ParticipantSource("none"),
            loser_to=None,
        )

    for index, slot_key in enumerate(l2_r1):
        left = play_in_keys[index * 2]
        right = play_in_keys[index * 2 + 1]
        payload = dict(me_slots.get(slot_key) or {})
        payload["source_a"] = {"kind": "winner", "slot": left, "seed": None}
        payload["source_b"] = {"kind": "winner", "slot": right, "seed": None}
        me_slots[slot_key] = payload
        slot = blueprint.slots.get(slot_key)
        if slot is not None:
            slot.source_a = ParticipantSource("winner", slot=left)
            slot.source_b = ParticipantSource("winner", slot=right)

    # Middle-band byes occupy L1-R1 alone, so those slots never drop a loser.
    for slot_key in _sorted_tree_round_slots(blueprint, "L1", 1):
        pair = slot_teams.get(slot_key) or [None, None]
        filled = [team_id for team_id in pair if team_id is not None]
        if len(filled) == 1:
            payload = dict(me_slots.get(slot_key) or {})
            payload["loser_to"] = None
            me_slots[slot_key] = payload
            slot = blueprint.slots.get(slot_key)
            if slot is not None:
                slot.loser_to = None

    config["me_slots"] = me_slots
    waves = [list(wave) for wave in (config.get("me_waves") or blueprint.waves or [])]
    if not waves:
        waves = [list(play_in_keys)]
    else:
        for slot_key in play_in_keys:
            if slot_key not in waves[0]:
                waves[0].append(slot_key)
    config["me_waves"] = waves
    if isinstance(blueprint.waves, list):
        blueprint.waves = waves

    loss_counts = config.setdefault("loss_counts", {})
    for team_id in team_ids:
        loss_counts[str(team_id)] = max(int(loss_counts.get(str(team_id), 0)), opening_losses)

    reseeded = set(state.get("losers_reseeded_rounds") or [])
    reseeded.add(_losers_round_reseed_key("L2", 0))
    state["losers_reseeded_rounds"] = sorted(reseeded)
    return True


def repair_unseated_split_losers(db: Session, stage: TournamentStage) -> bool:
    """Seat a triple-elim losers band that split-entry left off the bracket.

    Gold Cup sized fields (8 winners, 8 middle, 16 losers) hit this: L2 round 1
    has only 4 matches, so the old placer refused the band and the bracket
    page had no two-team series to draw.
    """
    if stage.format != "triple_elim":
        return False
    config = stage.config or {}
    if not config.get("me_slots"):
        return False
    if not _is_full_split_entry(config):
        return False
    winners_seeds = split_entry_winners_seeds(config)
    middle_seeds = split_entry_middle_seeds(config)
    if winners_seeds <= 0 or middle_seeds <= 0:
        return False

    seed_to_team = _entry_seed_map(db, stage)
    loser_ids = [
        seed_to_team[seed]
        for seed in sorted(seed_to_team)
        if seed > winners_seeds + middle_seeds
    ]
    if not loser_ids:
        return False

    state = _me_state(config)
    placed = {
        team_id
        for pair in (state.get("slot_teams") or {}).values()
        for team_id in (pair or [])
        if team_id is not None
    }
    if all(team_id in placed for team_id in loser_ids):
        return False

    blueprint = load_blueprint_from_config(config)
    if not _seat_oversized_losers_play_in(
        blueprint,
        config,
        state,
        team_ids=loser_ids,
        opening_losses=2,
    ):
        return False
    state["split_entry_losers_seeded"] = True
    _save_stage_config(stage, config)
    db.flush()
    return True


def _full_split_empty_winners_opener(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """True when a full-split winners opener has no teams and cannot be filled.

    Seeds above the winners band open in the middle or losers trees, so the
    winners-bracket slots those seeds would have filled stay empty. They must
    not block the opening wave.
    """
    if not _is_full_split_entry(config):
        return False
    slot = blueprint.slots.get(slot_key)
    if slot is None or slot.tree != "W" or int(slot.round) != 1:
        return False
    state = _me_state(config)
    if slot_key in (state.get("slot_winners") or {}):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
    if teams[0] is not None or teams[1] is not None:
        return False
    winners_seeds = split_entry_winners_seeds(config)
    for source in (slot.source_a, slot.source_b):
        if source.kind == "seed" and source.seed is not None and int(source.seed) <= winners_seeds:
            return False
        if source.kind not in {"seed", "none"}:
            return False
    return True


def is_full_split_vacated_winners_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    _seen: set[str] | None = None,
) -> bool:
    """True when a later winners slot can never be filled after compact W-R2 pairing.

    Full-split 32-team fields pair eight bye winners into four W-R2 series.
    Unused W-R2 feeders and the later rounds that wait on them stay empty.
    """
    if not _is_full_split_entry(config):
        return False
    slot = blueprint.slots.get(slot_key)
    if slot is None or slot.tree != "W" or int(slot.round) < 2:
        return False
    seen = _seen if _seen is not None else set()
    if slot_key in seen:
        return False
    seen.add(slot_key)
    state = _me_state(config)
    if slot_key in (state.get("slot_winners") or {}):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
    if teams[0] is not None or teams[1] is not None:
        return False
    # Compact pairing leaves unused W-R2 seats empty even though one W-R1 bye
    # winner still exists on the opposite feeder.
    if state.get("full_split_wr2_paired") and int(slot.round) == 2:
        return True
    for source in (slot.source_a, slot.source_b):
        if source.kind != "winner" or not source.slot:
            return False
        feeder = source.slot
        if feeder in (state.get("slot_winners") or {}):
            return False
        feeder_teams = (state.get("slot_teams") or {}).get(feeder) or [None, None]
        if feeder_teams[0] is not None or feeder_teams[1] is not None:
            return False
        if not (
            _full_split_empty_winners_opener(feeder, blueprint, config)
            or is_full_split_vacated_winners_slot(feeder, blueprint, config, _seen=seen)
        ):
            return False
    return True


def _full_split_dead_winners_feeder(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """True when a winners feeder will never produce a winner or loser."""
    return _full_split_empty_winners_opener(slot_key, blueprint, config) or is_full_split_vacated_winners_slot(
        slot_key, blueprint, config
    )


def _maybe_pair_full_split_winners_r2(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Pair full-split winners-band bye survivors into real W-R2 series.

    With reseed off, W-R2 still waits on empty opposite W-R1 slots. After those
    byes finish, seat the winners-band clubs into two-team quarterfinals and
    leave unused W-R2 slots empty so later rounds can follow those winners.
    """
    if not _is_full_split_entry(config):
        return False
    state = _me_state(config)
    wr1_slots = _sorted_winners_round_slots(blueprint, 1)
    empty_openers = [
        slot_key for slot_key in wr1_slots if _full_split_empty_winners_opener(slot_key, blueprint, config)
    ]
    if not empty_openers:
        return False
    occupied = [slot_key for slot_key in wr1_slots if slot_key not in empty_openers]
    slot_winners = state.get("slot_winners") or {}
    if not occupied or not all(slot_key in slot_winners for slot_key in occupied):
        return False

    wr2_slots = _sorted_wr2_slots(blueprint)
    if not wr2_slots:
        return False
    slot_teams = state.setdefault("slot_teams", {})
    if any(slot_key in slot_winners for slot_key in wr2_slots):
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in wr2_slots):
        return False

    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    winner_ids = [int(slot_winners[slot_key]) for slot_key in occupied]
    ordered_ids = sorted(winner_ids, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    teams = [db.get(Team, team_id) for team_id in ordered_ids]
    if any(team is None for team in teams) or len(teams) < 2:
        return False
    pairings = locked_bracket_pairings([team for team in teams if team is not None])
    if not pairings or len(pairings) > len(wr2_slots):
        return False

    for slot_key, (team_a, team_b) in zip(wr2_slots, pairings):
        slot_teams[slot_key] = [team_a.id, team_b.id]
    for slot_key in wr2_slots[len(pairings) :]:
        slot_teams[slot_key] = [None, None]
    state["full_split_wr2_paired"] = True
    if persist:
        _save_stage_config(stage, config)
    return True


def _full_split_compact_active(blueprint: BracketBlueprint, config: dict[str, Any]) -> bool:
    """True for Gold Cup sized full-split fields with a losers play-in."""
    if not _is_full_split_entry(config):
        return False
    state = _me_state(config)
    if state.get("full_split_wr2_paired"):
        return True
    return any(str(slot_key).startswith("L2-R0-") for slot_key in blueprint.slots)


def _slot_produced_no_loser(slot_key: str, state: dict[str, Any]) -> bool:
    """True when a decided slot was a bye and therefore drops nobody."""
    if slot_key not in (state.get("slot_winners") or {}):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
    filled = [team_id for team_id in teams if team_id is not None]
    return len(filled) == 1


def is_full_split_vacated_drop_slot(
    slot_key: str,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    _seen: set[str] | None = None,
) -> bool:
    """True when a compact full-split middle/losers slot can never be played.

    After winners quarterfinals, only four W-R2 losers drop. Middle byes and
    unused L1/L2 feeders leave later drop slots empty; those slots must not
    block the wave or show as phantom bracket cards.
    """
    if not _full_split_compact_active(blueprint, config):
        return False
    slot = blueprint.slots.get(slot_key)
    if slot is None or slot.tree not in {"L1", "L2"}:
        return False
    seen = _seen if _seen is not None else set()
    if slot_key in seen:
        return False
    seen.add(slot_key)
    state = _me_state(config)
    if _compact_full_split_unused_slot(state, slot_key):
        return True
    if slot_key in (state.get("slot_winners") or {}):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
    if teams[0] is not None or teams[1] is not None:
        return False
    if _compact_full_split_owns_slot(state, slot_key):
        return True

    def _source_dead(source: ParticipantSource) -> bool:
        if source.kind == "none" or not source.slot:
            return source.kind == "none"
        feeder = source.slot
        if source.kind == "loser" and _slot_produced_no_loser(feeder, state):
            return True
        if _full_split_dead_winners_feeder(feeder, blueprint, config):
            return True
        if is_full_split_vacated_winners_slot(feeder, blueprint, config):
            return True
        if is_full_split_vacated_drop_slot(feeder, blueprint, config, _seen=seen):
            return True
        feeder_teams = (state.get("slot_teams") or {}).get(feeder) or [None, None]
        if feeder in (state.get("slot_winners") or {}):
            return source.kind == "loser" and _slot_produced_no_loser(feeder, state)
        if feeder_teams[0] is not None or feeder_teams[1] is not None:
            return False
        feeder_slot = blueprint.slots.get(feeder)
        if feeder_slot is None:
            return True
        return False

    live_sides = 0
    for source in (slot.source_a, slot.source_b):
        if source.kind == "none":
            continue
        if _source_dead(source):
            continue
        live_sides += 1
    return live_sides == 0


def _full_split_loser_ids(state: dict[str, Any], slot_keys: list[str]) -> list[int] | None:
    losers: list[int] = []
    slot_winners = state.get("slot_winners") or {}
    slot_teams = state.get("slot_teams") or {}
    for slot_key in slot_keys:
        if slot_key not in slot_winners:
            return None
        teams = slot_teams.get(slot_key) or [None, None]
        if teams[0] is None or teams[1] is None:
            continue
        winner = slot_winners[slot_key]
        loser = teams[1] if teams[0] == winner else teams[0]
        if loser is None:
            return None
        losers.append(int(loser))
    return losers


def _auto_advance_full_split_bye(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    slot_key: str,
    team_id: int,
) -> None:
    state = _me_state(config)
    slot = blueprint.slots.get(slot_key)
    if slot is None:
        return
    slot_teams = state.setdefault("slot_teams", {})
    slot_teams[slot_key] = [team_id, None]
    series_length = _slot_series_length(config, slot)
    config.setdefault("series_wins", {})[slot_key] = {str(team_id): series_length // 2 + 1}
    _apply_series_result(db, stage, slot=slot, blueprint=blueprint, config=config, state=state)


def _full_split_two_team_slots(state: dict[str, Any], slot_keys: list[str]) -> list[str]:
    slot_teams = state.get("slot_teams") or {}
    return [
        slot_key
        for slot_key in slot_keys
        if ((slot_teams.get(slot_key) or [None, None])[0] is not None)
        and ((slot_teams.get(slot_key) or [None, None])[1] is not None)
    ]


def _full_split_winner_ids(state: dict[str, Any], slot_keys: list[str]) -> list[int] | None:
    slot_winners = state.get("slot_winners") or {}
    winners: list[int] = []
    for slot_key in slot_keys:
        if slot_key not in slot_winners:
            return None
        winners.append(int(slot_winners[slot_key]))
    return winners


def _maybe_pair_full_split_middle_round_one(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Pair the eight pool runners-up against each other in Middle Round 1."""
    if not _full_split_compact_active(blueprint, config):
        return False
    state = _me_state(config)
    if state.get("full_split_l1_r1_paired"):
        return False
    l1_r1 = _sorted_tree_round_slots(blueprint, "L1", 1)
    if len(l1_r1) < 2:
        return False
    slot_teams = state.setdefault("slot_teams", {})
    middle_ids: list[int] = []
    seen: set[int] = set()
    for slot_key in l1_r1:
        for team_id in slot_teams.get(slot_key) or []:
            if team_id is None:
                continue
            team_int = int(team_id)
            if team_int in seen:
                continue
            seen.add(team_int)
            middle_ids.append(team_int)
    if len(middle_ids) < 2:
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in l1_r1):
        return False
    slot_winners = state.get("slot_winners") or {}
    if any(slot_key in slot_winners for slot_key in l1_r1):
        return False

    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_ids = sorted(middle_ids, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    teams = [db.get(Team, team_id) for team_id in ordered_ids]
    if any(team is None for team in teams):
        return False
    pairings = locked_bracket_pairings([team for team in teams if team is not None])
    if not pairings or len(pairings) > len(l1_r1):
        return False
    for slot_key, (team_a, team_b) in zip(l1_r1, pairings):
        slot_teams[slot_key] = [team_a.id, team_b.id]
    _vacate_compact_unused_slots(config, state, l1_r1[len(pairings) :])
    state["full_split_l1_r1_paired"] = True
    if persist:
        _save_stage_config(stage, config)
    return True


def _maybe_pair_full_split_middle_drop_round(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Seat Middle Round 1 winners against winners-quarterfinal losers.

    That drop round is Middle Round 2. Middle Round 1 itself is the eight
    pool runners-up playing each other.
    """
    if not _full_split_compact_active(blueprint, config):
        return False
    state = _me_state(config)
    if not state.get("full_split_l1_r1_paired") or state.get("full_split_l1_r2_paired"):
        return False
    wr2_slots = _full_split_two_team_slots(state, _sorted_wr2_slots(blueprint))
    if not wr2_slots:
        return False
    slot_winners = state.get("slot_winners") or {}
    if not all(slot_key in slot_winners for slot_key in wr2_slots):
        return False
    middle_slots = _full_split_two_team_slots(state, _sorted_tree_round_slots(blueprint, "L1", 1))
    if not middle_slots or not all(slot_key in slot_winners for slot_key in middle_slots):
        return False
    drop_losers = _full_split_loser_ids(state, wr2_slots)
    middle_winners = _full_split_winner_ids(state, middle_slots)
    if drop_losers is None or middle_winners is None or not drop_losers or not middle_winners:
        return False
    series_count = min(len(drop_losers), len(middle_winners))
    l1_r2 = _sorted_tree_round_slots(blueprint, "L1", 2)
    if series_count <= 0 or len(l1_r2) < series_count:
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in l1_r2):
        return False

    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_middle = sorted(middle_winners, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    ordered_losers = sorted(drop_losers, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    slot_teams = state.setdefault("slot_teams", {})
    seated: set[int] = set()
    for index, slot_key in enumerate(l1_r2[:series_count]):
        middle_id = ordered_middle[index]
        loser_id = ordered_losers[-(index + 1)]
        if middle_id in seated or loser_id in seated or middle_id == loser_id:
            return False
        seated.add(middle_id)
        seated.add(loser_id)
        slot_teams[slot_key] = [middle_id, loser_id]
    _vacate_compact_unused_slots(config, state, l1_r2[series_count:])
    state["full_split_l1_r2_paired"] = True
    if persist:
        _save_stage_config(stage, config)
    return True


def _maybe_pair_full_split_l2_drop_round(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Seat losers play-in survivors against Middle Round 2 losers.

    Middle Round 1 losers wait for Losers Round 3. Losers Round 2 is the
    four L2-R1 winners against the four Middle Round 2 losers.
    """
    if not _full_split_compact_active(blueprint, config):
        return False
    state = _me_state(config)
    if not state.get("full_split_l1_r2_paired") or state.get("full_split_l2_r2_paired"):
        return False
    l2_r1 = _sorted_tree_round_slots(blueprint, "L2", 1)
    slot_winners = state.get("slot_winners") or {}
    if not l2_r1 or not all(slot_key in slot_winners for slot_key in l2_r1):
        return False
    played_middle = _full_split_two_team_slots(state, _sorted_tree_round_slots(blueprint, "L1", 2))
    if not played_middle or not all(slot_key in slot_winners for slot_key in played_middle):
        return False
    survivors = [int(slot_winners[slot_key]) for slot_key in l2_r1]
    drops = _full_split_loser_ids(state, played_middle)
    if drops is None or len(survivors) != len(drops) or not survivors:
        return False
    l2_r2 = _sorted_tree_round_slots(blueprint, "L2", 2)
    if len(l2_r2) < len(survivors):
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in l2_r2):
        return False

    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_survivors = sorted(survivors, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    ordered_drops = sorted(drops, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    slot_teams = state.setdefault("slot_teams", {})
    for index, slot_key in enumerate(l2_r2[: len(ordered_survivors)]):
        slot_teams[slot_key] = [ordered_survivors[index], ordered_drops[-(index + 1)]]
    _vacate_compact_unused_slots(config, state, l2_r2[len(ordered_survivors) :])
    state["full_split_l2_r2_paired"] = True
    if persist:
        _save_stage_config(stage, config)
    return True


def _maybe_pair_full_split_l2_consolidation(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Seat Losers Round 2 winners against Middle Round 1 losers."""
    if not _full_split_compact_active(blueprint, config):
        return False
    state = _me_state(config)
    if (
        not state.get("full_split_l2_r2_paired")
        or not state.get("full_split_l1_r1_paired")
        or state.get("full_split_l2_r3_paired")
    ):
        return False
    l2_r2 = _full_split_two_team_slots(state, _sorted_tree_round_slots(blueprint, "L2", 2))
    slot_winners = state.get("slot_winners") or {}
    if not l2_r2 or not all(slot_key in slot_winners for slot_key in l2_r2):
        return False
    middle_drop = _full_split_two_team_slots(state, _sorted_tree_round_slots(blueprint, "L1", 1))
    if not middle_drop or not all(slot_key in slot_winners for slot_key in middle_drop):
        return False
    survivors = [int(slot_winners[slot_key]) for slot_key in l2_r2]
    drops = _full_split_loser_ids(state, middle_drop)
    if drops is None or not survivors or not drops:
        return False
    series_count = min(len(survivors), len(drops))
    l2_r3 = _sorted_tree_round_slots(blueprint, "L2", 3)
    if series_count <= 0 or len(l2_r3) < series_count:
        return False
    played = _slot_keys_with_games(db, stage)
    # Leftover scheduled games on unused tree slots must not block compact pairing.
    if any(slot_key in played for slot_key in l2_r3[:series_count]):
        return False
    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_survivors = sorted(survivors, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    ordered_drops = sorted(drops, key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    slot_teams = state.setdefault("slot_teams", {})
    seated: set[int] = set()
    for index, slot_key in enumerate(l2_r3[:series_count]):
        survivor_id = ordered_survivors[index]
        drop_id = ordered_drops[-(index + 1)]
        if survivor_id in seated or drop_id in seated or survivor_id == drop_id:
            return False
        seated.add(survivor_id)
        seated.add(drop_id)
        slot_teams[slot_key] = [survivor_id, drop_id]
    _vacate_compact_unused_slots(config, state, l2_r3[series_count:])
    state["full_split_l2_r3_paired"] = True
    if persist:
        _save_stage_config(stage, config)
    return True


def _compact_round_key(tree: str, round_number: int) -> str:
    return f"{tree}-R{int(round_number)}"


def _compact_paired_rounds(state: dict[str, Any]) -> set[str]:
    paired = set(state.get("full_split_compact_paired_rounds") or [])
    if state.get("full_split_wr2_paired"):
        paired.add("W-R2")
    if state.get("full_split_l1_r1_paired"):
        paired.add("L1-R1")
    if state.get("full_split_l1_r2_paired"):
        paired.add("L1-R2")
    if state.get("full_split_l2_r2_paired"):
        paired.add("L2-R2")
    if state.get("full_split_l2_r3_paired"):
        paired.add("L2-R3")
    return paired


def _mark_compact_round_paired(state: dict[str, Any], tree: str, round_number: int) -> None:
    paired = _compact_paired_rounds(state)
    paired.add(_compact_round_key(tree, round_number))
    state["full_split_compact_paired_rounds"] = sorted(paired)


def _full_split_round_decided(
    state: dict[str, Any],
    blueprint: BracketBlueprint,
    tree: str,
    round_number: int,
) -> bool:
    round_slots = _sorted_tree_round_slots(blueprint, tree, round_number)
    two_team = _full_split_two_team_slots(state, round_slots)
    slot_winners = state.get("slot_winners") or {}
    decided_byes = 0
    for slot_key in round_slots:
        pair = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
        filled = [team_id for team_id in pair if team_id is not None]
        if len(filled) == 1 and slot_key not in slot_winners:
            return False
        if len(filled) == 1 and slot_key in slot_winners:
            decided_byes += 1
    if not two_team and decided_byes == 0:
        return False
    return all(slot_key in slot_winners for slot_key in two_team)


def _compact_round_entrants(
    state: dict[str, Any],
    blueprint: BracketBlueprint,
    tree: str,
    round_number: int,
) -> list[int] | None:
    slots = _sorted_tree_round_slots(blueprint, tree, round_number)
    two_team = _full_split_two_team_slots(state, slots)
    winners = _full_split_winner_ids(state, two_team)
    if winners is None:
        return None
    slot_winners = state.get("slot_winners") or {}
    for slot_key in slots:
        pair = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
        if pair[0] is not None and pair[1] is None and slot_key in slot_winners:
            winners.append(int(slot_winners[slot_key]))
    return winners


def _seat_compact_survivor_vs_drop(
    db: Session,
    stage: TournamentStage,
    config: dict[str, Any],
    state: dict[str, Any],
    slot_keys: list[str],
    survivors: list[int],
    drops: list[int],
) -> bool:
    """Seat equal survivor and drop counts as two-team series."""
    if not survivors or not drops or len(survivors) != len(drops) or not slot_keys:
        return False
    if len(slot_keys) < len(survivors):
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in slot_keys[: len(survivors)]):
        return False
    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_survivors = sorted((int(team_id) for team_id in survivors), key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    ordered_drops = sorted((int(team_id) for team_id in drops), key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    if len(set(ordered_survivors + ordered_drops)) != len(ordered_survivors) + len(ordered_drops):
        return False
    slot_teams = state.setdefault("slot_teams", {})
    seated: set[int] = set()
    for index, slot_key in enumerate(slot_keys[: len(ordered_survivors)]):
        survivor_id = ordered_survivors[index]
        drop_id = ordered_drops[-(index + 1)]
        if survivor_id in seated or drop_id in seated or survivor_id == drop_id:
            return False
        seated.add(survivor_id)
        seated.add(drop_id)
        slot_teams[slot_key] = [survivor_id, drop_id]
    _vacate_compact_unused_slots(config, state, slot_keys[len(ordered_survivors) :])
    return True


def _seat_compact_round(
    db: Session,
    stage: TournamentStage,
    config: dict[str, Any],
    state: dict[str, Any],
    slot_keys: list[str],
    team_ids: list[int],
) -> bool:
    """Seat a compact round as two-team series, with one hidden bye when the count is odd."""
    if not team_ids or not slot_keys:
        return False
    played = _slot_keys_with_games(db, stage)
    if any(slot_key in played for slot_key in slot_keys):
        return False
    seed_to_team = _entry_seed_map(db, stage)
    team_to_seed = {team_id: seed for seed, team_id in seed_to_team.items()}
    ordered_ids = sorted((int(team_id) for team_id in team_ids), key=lambda team_id: int(team_to_seed.get(team_id, 999)))
    if len(set(ordered_ids)) != len(ordered_ids):
        return False
    bye_id = None
    pair_ids = ordered_ids
    if len(ordered_ids) % 2:
        bye_id = ordered_ids[0]
        pair_ids = ordered_ids[1:]
    pairings = []
    if pair_ids:
        teams = [db.get(Team, team_id) for team_id in pair_ids]
        if any(team is None for team in teams):
            return False
        pairings = locked_bracket_pairings([team for team in teams if team is not None])
    needed = len(pairings) + (1 if bye_id is not None else 0)
    if needed <= 0 or needed > len(slot_keys):
        return False
    slot_teams = state.setdefault("slot_teams", {})
    for slot_key, (team_a, team_b) in zip(slot_keys, pairings):
        slot_teams[slot_key] = [team_a.id, team_b.id]
    next_index = len(pairings)
    if bye_id is not None:
        slot_teams[slot_keys[next_index]] = [bye_id, None]
        next_index += 1
    _vacate_compact_unused_slots(config, state, slot_keys[next_index:])
    return True


def _maybe_pair_full_split_later_rounds(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Pair later compact Gold Cup rounds from survivors and the matching drop."""
    if not _full_split_compact_active(blueprint, config):
        return False
    state = _me_state(config)
    if not state.get("full_split_l1_r1_paired"):
        return False
    changed = False
    plans = (
        ("W", 3, ("W", 2), None),
        ("W", 4, ("W", 3), None),
        ("W", 5, ("W", 4), None),
        ("L1", 3, ("L1", 2), None),
        ("L1", 4, ("L1", 3), ("W", 3)),
        ("L1", 5, ("L1", 4), None),
        ("L1", 6, ("L1", 5), ("W", 4)),
        ("L1", 7, ("L1", 6), None),
        ("L1", 8, ("L1", 7), ("W", 5)),
        # After Losers Round 3, four survivors remain. Consolidate them first.
        # Dumping Middle Round 3's two losers into that four-club field seats
        # six clubs and three Losers Round 4 series.
        ("L2", 4, ("L2", 3), None),
        ("L2", 5, ("L2", 4), ("L1", 3)),
        ("L2", 6, ("L2", 5), ("L1", 4)),
        ("L2", 7, ("L2", 6), None),
        ("L2", 8, ("L2", 7), ("L1", 5)),
        ("L2", 9, ("L2", 8), ("L1", 6)),
        ("L2", 10, ("L2", 9), ("L1", 7)),
        ("L2", 11, ("L2", 10), ("L1", 8)),
    )
    for tree, round_number, survivor_round, drop_round in plans:
        if _compact_round_key(tree, round_number) in _compact_paired_rounds(state):
            existing = _full_split_two_team_slots(
                state, _sorted_tree_round_slots(blueprint, tree, round_number)
            )
            if existing:
                continue
        survivor_tree, survivor_number = survivor_round
        if not _full_split_round_decided(state, blueprint, survivor_tree, survivor_number):
            continue
        entrants = _compact_round_entrants(state, blueprint, survivor_tree, survivor_number)
        if not entrants:
            continue
        if drop_round is not None:
            drop_tree, drop_number = drop_round
            if not _full_split_round_decided(state, blueprint, drop_tree, drop_number):
                continue
            drops = _full_split_loser_ids(
                state,
                _full_split_two_team_slots(state, _sorted_tree_round_slots(blueprint, drop_tree, drop_number)),
            )
            if drops is None:
                continue
            # A bye-only drop round produces no clubs. Consolidate the
            # survivors instead of waiting for a drop that will never arrive.
            # Gold Cup Winner Finals can be a compact W-R5 bye, which used to
            # leave Middle Round 8 as a one-club seat and stall the stage.
            if not drops:
                drop_round = None
            # A drop round is complete only when every survivor has a drop
            # partner. Unequal counts must consolidate first, not seat an extra
            # mixed series.
            elif len(entrants) != len(drops):
                continue
        slot_keys = _sorted_tree_round_slots(blueprint, tree, round_number)
        seated = False
        if tree == "L2" and drop_round is not None:
            seated = _seat_compact_survivor_vs_drop(
                db, stage, config, state, slot_keys, list(entrants), list(drops)
            )
        else:
            if drop_round is not None:
                entrants = list(entrants) + list(drops)
            seated = _seat_compact_round(db, stage, config, state, slot_keys, entrants)
        if not seated:
            continue
        _mark_compact_round_paired(state, tree, round_number)
        changed = True
    if changed and persist:
        _save_stage_config(stage, config)
    return changed


def _maybe_pair_full_split_continuation(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    persist: bool = True,
) -> bool:
    """Apply compact full-split middle and losers seating after winners QFs."""
    changed = False
    changed = _maybe_pair_full_split_middle_round_one(db, stage, blueprint, config, persist=False) or changed
    changed = _maybe_pair_full_split_middle_drop_round(db, stage, blueprint, config, persist=False) or changed
    changed = _maybe_pair_full_split_l2_drop_round(db, stage, blueprint, config, persist=False) or changed
    changed = _maybe_pair_full_split_l2_consolidation(db, stage, blueprint, config, persist=False) or changed
    changed = _maybe_pair_full_split_later_rounds(db, stage, blueprint, config, persist=False) or changed
    if changed and persist:
        _save_stage_config(stage, config)
    return changed


def _compact_full_split_owns_slot(state: dict[str, Any], slot_key: str) -> bool:
    """True when compact full-split seating already owns this round's matchups."""
    if state.get("full_split_wr2_paired") and str(slot_key).startswith("W-R2-"):
        return True
    if state.get("full_split_l1_r1_paired") and str(slot_key).startswith("L1-R1-"):
        return True
    if state.get("full_split_l1_r2_paired") and str(slot_key).startswith("L1-R2-"):
        return True
    if state.get("full_split_l2_r2_paired") and str(slot_key).startswith("L2-R2-"):
        return True
    if state.get("full_split_l2_r3_paired") and str(slot_key).startswith("L2-R3-"):
        return True
    parts = str(slot_key).split("-")
    if len(parts) >= 2 and f"{parts[0]}-{parts[1]}" in set(state.get("full_split_compact_paired_rounds") or []):
        return True
    return False


def _compact_full_split_unused_slot(state: dict[str, Any], slot_key: str) -> bool:
    """True when compact seating vacated this slot and it must not advance anyone."""
    unused = set(state.get("compact_unused_slots") or [])
    if slot_key in unused:
        return True
    if not _compact_full_split_owns_slot(state, slot_key):
        return False
    teams = (state.get("slot_teams") or {}).get(slot_key) or [None, None]
    return teams[0] is None and teams[1] is None


def _vacate_compact_unused_slots(
    config: dict[str, Any],
    state: dict[str, Any],
    slot_keys: list[str],
) -> None:
    """Clear leftover seating, winners, and series wins on compact unused slots."""
    slot_teams = state.setdefault("slot_teams", {})
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})
    unused = set(state.get("compact_unused_slots") or [])
    for slot_key in slot_keys:
        slot_teams[slot_key] = [None, None]
        slot_winners.pop(slot_key, None)
        series_wins.pop(slot_key, None)
        unused.add(slot_key)
    state["compact_unused_slots"] = sorted(unused)


def full_split_round_label(
    tree: str | None,
    round_number: int,
    max_round: int | None,
    config: dict[str, Any] | None,
) -> str | None:
    """Display labels for Gold Cup compact full-split rounds."""
    config = config or {}
    slots = config.get("me_slots") or {}
    if not any(str(slot_key).startswith("L2-R0-") for slot_key in slots):
        return None
    tree_key = (tree or "W").upper()
    if tree_key == "W":
        if round_number <= 1:
            return "Winners Byes"
        if round_number == 2:
            return "Quarterfinals"
        if round_number == 3:
            return "Semifinals"
        return "Winner Finals"
    if tree_key == "L1":
        from backend.sim.multi_elim_bracket import bracket_round_label

        return bracket_round_label("L1", int(round_number), max_round)
    return None


def _seed_split_entry_losers_r1(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    seed_to_team: dict[int, int],
    winners_seeds: int,
) -> None:
    """Place non-winners split-entry seeds into losers trees with opening losses.

    Double elim (and TE without a middle band): seeds > winners_seeds open in
    L / L1 R1 with one loss.

    Triple elim with middle: seeds winners_seeds+1 .. winners+middle open in L1
    with one loss; seeds above that open in L2 with two losses.
    """
    non_winners = sorted(seed for seed in seed_to_team if seed > winners_seeds)
    if not non_winners:
        return

    middle_seeds = split_entry_middle_seeds(config)
    has_l1 = bool(_sorted_tree_round_slots(blueprint, "L1", 1))
    has_l2 = bool(_sorted_tree_round_slots(blueprint, "L2", 1))
    use_three_band = has_l1 and has_l2 and (middle_seeds > 0 or _entry_by_finish_has_middle(config))

    if use_three_band:
        if middle_seeds <= 0:
            # Infer middle band size when middle_seeds was omitted but paths include middle.
            l1_slots = _sorted_tree_round_slots(blueprint, "L1", 1)
            l2_slots = _sorted_tree_round_slots(blueprint, "L2", 1)
            for candidate in (len(l1_slots) * 2, len(l1_slots)):
                if candidate and candidate <= len(non_winners):
                    remainder = len(non_winners) - candidate
                    if remainder in {0, len(l2_slots), len(l2_slots) * 2}:
                        middle_seeds = candidate
                        break

        middle_seed_nums = [seed for seed in non_winners if seed <= winners_seeds + middle_seeds]
        loser_seed_nums = [seed for seed in non_winners if seed > winners_seeds + middle_seeds]
        middle_teams = [seed_to_team[seed] for seed in middle_seed_nums]
        loser_teams = [seed_to_team[seed] for seed in loser_seed_nums]

        placed_middle = _place_split_entry_band(
            blueprint,
            state,
            config,
            tree="L1",
            team_ids=middle_teams,
            opening_losses=1,
        )
        placed_losers = True
        if loser_teams:
            placed_losers = _place_split_entry_band(
                blueprint,
                state,
                config,
                tree="L2",
                team_ids=loser_teams,
                opening_losses=2,
            )
            if not placed_losers:
                placed_losers = _seat_oversized_losers_play_in(
                    blueprint,
                    config,
                    state,
                    team_ids=loser_teams,
                    opening_losses=2,
                )
        losers_ready = (not loser_teams) or placed_losers
        if losers_ready and (placed_middle or placed_losers):
            state["split_entry_losers_seeded"] = True
            if middle_seeds > 0 and not config.get("middle_seeds"):
                config["middle_seeds"] = middle_seeds
        return

    # Classic two-band: everything above winners opens in the first losers tree.
    loser_teams = [seed_to_team[seed] for seed in non_winners]
    lr1_slots = _sorted_tree_round_slots(blueprint, "L", 1)
    tree = "L"
    if not lr1_slots:
        for candidate in _loser_trees(blueprint):
            lr1_slots = _sorted_tree_round_slots(blueprint, candidate, 1)
            if lr1_slots:
                tree = candidate
                break
    if not lr1_slots:
        return
    if _place_split_entry_band(
        blueprint,
        state,
        config,
        tree=tree,
        team_ids=loser_teams,
        opening_losses=1,
    ):
        state["split_entry_losers_seeded"] = True


# -----------------------------------------------------------------------------
# Slot Sorting Helpers
# -----------------------------------------------------------------------------


def _bracket_slot_sort_key(slot_key: str) -> tuple[int, str, int]:
    """Sort key: independent bracket index, then path, then numeric match order."""
    return bracket_slot_sort_key(slot_key)


def _sorted_wr1_slots(blueprint: BracketBlueprint) -> list[str]:
    """All winners round 1 slot keys in match order."""
    return _sorted_winners_round_slots(blueprint, 1)


def _sorted_wr2_slots(blueprint: BracketBlueprint) -> list[str]:
    """All winners round 2 slot keys in match order."""
    return _sorted_winners_round_slots(blueprint, 2)


def _sorted_winners_round_slots(blueprint: BracketBlueprint, round_number: int) -> list[str]:
    """All winners-bracket slot keys for a given round, sorted by match index.

    Matches by slot.tree/round so independent ``B{n}-W-R…`` keys are included.
    """
    return sorted(
        (
            slot_key
            for slot_key, slot in blueprint.slots.items()
            if slot.tree == "W" and int(slot.round) == int(round_number)
        ),
        key=_bracket_slot_sort_key,
    )


def _max_winners_round(blueprint: BracketBlueprint) -> int:
    """Highest round number in the winners bracket."""
    return max((slot.round for slot in blueprint.slots.values() if slot.tree == "W"), default=0)


def _loser_trees(blueprint: BracketBlueprint) -> list[str]:
    """Sorted list of losers-bracket tree names (L, L1, L2, …)."""
    return sorted({slot.tree for slot in blueprint.slots.values() if slot.tree.startswith("L")})


def _sorted_tree_round_slots(blueprint: BracketBlueprint, tree: str, round_number: int) -> list[str]:
    """All slot keys for a given tree and round, sorted by match index.

    Matches by slot.tree/round so independent ``B{n}-`` prefixed keys work.
    """
    return sorted(
        (
            slot_key
            for slot_key, slot in blueprint.slots.items()
            if slot.tree == tree and int(slot.round) == int(round_number)
        ),
        key=_bracket_slot_sort_key,
    )


def _max_losers_round(blueprint: BracketBlueprint, tree: str) -> int:
    """Highest round number within one losers bracket tree."""
    return max((slot.round for slot in blueprint.slots.values() if slot.tree == tree), default=0)


def _losers_round_reseed_key(tree: str, round_number: int) -> str:
    """Key used to track whether a losers round has been reseeded."""
    return f"{tree}-R{round_number}"


# -----------------------------------------------------------------------------
# Reseed Data Collection
# -----------------------------------------------------------------------------


def _losers_from_completed_slots(
    state: dict[str, Any],
    slot_winners: dict[str, int],
    slot_keys: list[str],
) -> list[int] | None:
    """Collect the loser team id from each completed slot in the given list.

    Decided bye slots (a lone team with no opponent) contribute no loser.
    Returns None if any slot is not yet decided.
    """
    losers: list[int] = []
    for slot_key in slot_keys:
        if slot_key not in slot_winners:
            return None
        teams = state.get("slot_teams", {}).get(slot_key)
        if not teams or (teams[0] is None and teams[1] is None):
            return None
        if teams[0] is None or teams[1] is None:
            # Plain: Bye — the winner advanced without an opponent, nobody drops.
            continue
        winner = slot_winners[slot_key]
        loser = teams[1] if teams[0] == winner else teams[0]
        losers.append(loser)
    return losers


def _winners_from_completed_slots(
    slot_winners: dict[str, int],
    slot_keys: list[str],
    *,
    blueprint: BracketBlueprint | None = None,
) -> list[int] | None:
    """Collect the winner team id from each slot in the given list.

    Structurally vacated slots are skipped when a blueprint is provided.
    Returns None if any remaining slot is not yet decided.
    """
    winners: list[int] = []
    for slot_key in slot_keys:
        if blueprint is not None:
            slot = blueprint.slots.get(slot_key)
            if slot is not None and _slot_feed_capacity(slot, blueprint) == 0:
                continue
        winner = slot_winners.get(slot_key)
        if winner is None:
            return None
        winners.append(winner)
    return winners


def _losers_round_expected_team_count(blueprint: BracketBlueprint, lr_slots: list[str]) -> int:
    """How many teams reseed should place into a losers round (byes count as 1)."""
    return sum(
        _slot_feed_capacity(blueprint.slots[slot_key], blueprint)
        for slot_key in lr_slots
        if slot_key in blueprint.slots
    )


def _collect_team_ids_for_losers_round_reseed(
    blueprint: BracketBlueprint,
    *,
    tree: str,
    lr_round: int,
    state: dict[str, Any],
    slot_winners: dict[str, int],
) -> list[int] | None:
    """Gather all teams that should be re-paired for a losers-bracket round.

    Walks each live slot's blueprint feeders (winner / loser / none) so both the
    classic W→L pattern and the L1-sized L2 tree (SIM-285) collect the right
    teams. Expected size follows blueprint feed capacity (byes count as 1).
    """
    lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
    if not lr_slots:
        return None

    team_ids: list[int] = []
    for slot_key in lr_slots:
        slot = blueprint.slots.get(slot_key)
        if slot is None or _slot_feed_capacity(slot, blueprint) == 0:
            continue
        for source in (slot.source_a, slot.source_b):
            if source.kind == "none" or not source.slot:
                continue
            feeder_key = source.slot
            feeder_slot = blueprint.slots.get(feeder_key)
            if feeder_slot is not None and _slot_feed_capacity(feeder_slot, blueprint) == 0:
                continue
            if source.kind == "winner":
                winner = slot_winners.get(feeder_key)
                if winner is None:
                    return None
                team_ids.append(winner)
            elif source.kind == "loser":
                if feeder_key not in slot_winners:
                    return None
                teams = state.get("slot_teams", {}).get(feeder_key)
                if not teams or (teams[0] is None and teams[1] is None):
                    return None
                if teams[0] is None or teams[1] is None:
                    # Plain: Bye feeder — no loser drops into this L slot.
                    continue
                winner = slot_winners[feeder_key]
                loser = teams[1] if teams[0] == winner else teams[0]
                team_ids.append(loser)

    expected = _losers_round_expected_team_count(blueprint, lr_slots)
    if expected <= 0 or len(team_ids) != expected:
        return None
    return team_ids


def _place_losers_reseed_teams(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    lr_slots: list[str],
    ordered_teams: list[Team],
    state: dict[str, Any],
) -> bool:
    """Place reseeded teams into losers slots, supporting full matches and byes."""
    slot_teams = state.setdefault("slot_teams", {})
    full_slots = [
        slot_key
        for slot_key in lr_slots
        if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) == 2
    ]
    bye_slots = [
        slot_key
        for slot_key in lr_slots
        if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) == 1
    ]
    if len(ordered_teams) != len(full_slots) * 2 + len(bye_slots):
        return False

    _clear_losers_reseed_slot_state(state, config, lr_slots)
    full_teams = ordered_teams[: len(full_slots) * 2]
    bye_teams = ordered_teams[len(full_slots) * 2 :]
    if full_slots:
        pairings = standard_bracket_pairings(full_teams)
        if len(pairings) != len(full_slots):
            return False
        for slot_key, (team_a, team_b) in zip(full_slots, pairings):
            slot_teams[slot_key] = [team_a.id, team_b.id]
    series_wins = config.setdefault("series_wins", {})
    slot_winners = state.setdefault("slot_winners", {})
    for slot_key, team in zip(bye_slots, bye_teams):
        slot = blueprint.slots[slot_key]
        slot_teams[slot_key] = [team.id, None]
        series_length = _slot_series_length(config, slot)
        series_wins[slot_key] = {str(team.id): series_length // 2 + 1}
        slot_winners[slot_key] = team.id
        _apply_series_result(db, stage, slot=slot, blueprint=blueprint, config=config, state=state)
    return True


# -----------------------------------------------------------------------------
# Play-In Reseed and Repair
# -----------------------------------------------------------------------------


def _play_in_wr1_slot_groups(blueprint: BracketBlueprint, *, play_in_byes: int) -> tuple[list[str], list[str]]:
    """Split winners R1 into bye slots (top half) and play-in slots (bottom half)."""
    wr1_slots = _sorted_wr1_slots(blueprint)
    if play_in_byes <= 0 or not wr1_slots:
        return [], []
    return wr1_slots[:play_in_byes], wr1_slots[play_in_byes : play_in_byes * 2]


def _maybe_apply_play_in_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """After winners R1, pair bye advancers with play-in winners instead of bye-vs-bye.

    Top seeds that had byes should face play-in survivors in round 2, not each
    other. This replaces the default W-R2 pairings once R1 is complete.
    """
    play_in_byes = ensure_play_in_config(config)
    if play_in_byes <= 0:
        return

    state = _me_state(config)
    if state.get("play_in_reseed_applied"):
        return

    slot_winners = state.get("slot_winners", {})
    bye_slots, play_in_slots = _play_in_wr1_slot_groups(blueprint, play_in_byes=play_in_byes)
    if len(bye_slots) < play_in_byes or len(play_in_slots) < play_in_byes:
        return
    required_slots = bye_slots[:play_in_byes] + play_in_slots[:play_in_byes]
    if not all(slot_key in slot_winners for slot_key in required_slots):
        return

    bye_teams: list[Team] = []
    play_in_winners: list[Team] = []
    for slot_key in bye_slots[:play_in_byes]:
        winner_id = slot_winners[slot_key]
        team = db.get(Team, winner_id)
        if team is None:
            return
        bye_teams.append(team)
    for slot_key in play_in_slots[:play_in_byes]:
        winner_id = slot_winners[slot_key]
        team = db.get(Team, winner_id)
        if team is None:
            return
        play_in_winners.append(team)

    seeding = parse_bracket_seeding_config(config)
    if seeding.reseed_each_round:
        # Plain: reseed_each_round → 1 vs lowest remaining seed among all W-R1 survivors.
        survivors = bye_teams + play_in_winners
        ordered = order_teams_for_reseed(db, stage, survivors, config, seeding=seeding)
        pairings = standard_bracket_pairings(ordered)
    else:
        # Plain: fixed bracket — bye seed i faces the play-in slot-i winner.
        pairings = play_in_quarterfinal_pairings(bye_teams, play_in_winners)
    wr2_slots = _sorted_wr2_slots(blueprint)
    if len(pairings) != len(wr2_slots):
        return
    slot_teams = state.setdefault("slot_teams", {})
    for slot_key, (team_a, team_b) in zip(wr2_slots, pairings):
        slot_teams[slot_key] = [team_a.id, team_b.id]

    state["play_in_reseed_applied"] = True
    if seeding.reseed_each_round:
        reseeded = set(state.get("winners_reseeded_rounds") or [])
        reseeded.add(2)
        state["winners_reseeded_rounds"] = sorted(reseeded)
    _save_stage_config(stage, config)


def _maybe_apply_winners_round_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """After a winners round completes, pair survivors by seed (1 vs N, 2 vs N-1, …).

    Only runs when reseed_each_round is enabled in bracket seeding config.
    Skips W-round 2 when play-in reseed already handled that round.
    """
    seeding = parse_bracket_seeding_config(config)
    if not seeding.reseed_each_round:
        return

    play_in_byes = play_in_byes_count(config)
    state = _me_state(config)
    slot_winners = state.get("slot_winners", {})
    reseeded_rounds = set(state.get("winners_reseeded_rounds") or [])
    slot_teams = state.setdefault("slot_teams", {})
    max_round = _max_winners_round(blueprint)

    for round_number in range(1, max_round):
        next_round = round_number + 1
        # Skip W-R2 only when play-in reseed owns that round (non-empty play-in half).
        if play_in_byes > 0 and next_round == 2:
            _, play_in_slots = _play_in_wr1_slot_groups(blueprint, play_in_byes=play_in_byes)
            if play_in_slots:
                continue
        if next_round in reseeded_rounds:
            continue
        current_round_slots = _sorted_winners_round_slots(blueprint, round_number)
        if not current_round_slots or not all(slot_key in slot_winners for slot_key in current_round_slots):
            continue

        next_round_slots = _sorted_winners_round_slots(blueprint, next_round)
        if not next_round_slots:
            continue

        winner_teams: list[Team] = []
        for slot_key in current_round_slots:
            team = db.get(Team, slot_winners[slot_key])
            if team is None:
                return
            winner_teams.append(team)

        ordered = order_teams_for_reseed(db, stage, winner_teams, config, seeding=seeding)
        pairings = standard_bracket_pairings(ordered)
        if len(pairings) != len(next_round_slots):
            return

        for slot_key in next_round_slots:
            slot_teams.pop(slot_key, None)
        for slot_key, (team_a, team_b) in zip(next_round_slots, pairings):
            slot_teams[slot_key] = [team_a.id, team_b.id]

        reseeded_rounds.add(next_round)
        state["winners_reseeded_rounds"] = sorted(reseeded_rounds)
        _save_stage_config(stage, config)


def _is_full_split_entry(config: dict[str, Any]) -> bool:
    """True when every winners seed byes W-R1 and non-winners open in L / L1 / L2."""
    winners_seeds = split_entry_winners_seeds(config)
    if winners_seeds <= 0:
        return False
    if (_me_state(config)).get("split_entry_losers_seeded"):
        return True
    team_count = int(config.get("team_count") or 0)
    middle_seeds = split_entry_middle_seeds(config)
    if middle_seeds > 0 and team_count >= winners_seeds + middle_seeds:
        return True
    if _entry_by_finish_has_middle(config) and team_count > winners_seeds:
        return True
    if team_count == winners_seeds * 2:
        return True
    # SIM-367: 5th/6th → losers in a 6-team (4+2) field, etc.
    if _is_asymmetric_double_elim_split(config, winners_seeds=winners_seeds, team_count=team_count):
        return True
    return False


def _apply_split_entry_opening_losses(
    config: dict[str, Any],
    entries: list,
    loss_counts: dict[str, int],
) -> None:
    """Seed baseline losses for split-entry middle (1) and losers (1 or 2) bands."""
    winners_seeds = split_entry_winners_seeds(config)
    if winners_seeds <= 0:
        return
    middle_seeds = split_entry_middle_seeds(config)
    three_band = middle_seeds > 0 or _entry_by_finish_has_middle(config)
    for entry in entries:
        if entry.seed is None or entry.seed <= winners_seeds:
            continue
        team_key = str(entry.team_id)
        if three_band and middle_seeds > 0 and entry.seed <= winners_seeds + middle_seeds:
            opening = 1
        elif three_band and middle_seeds > 0:
            opening = 2
        else:
            opening = 1
        loss_counts[team_key] = max(int(loss_counts.get(team_key, 0)), opening)


def _maybe_apply_play_in_losers_r1_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    tree: str,
    seeding,
) -> bool:
    """Pair losers R1 when play-in byes vacate top-half L-R1 slots.

    Bottom-half L-R1 slots reseed play-in W-R1 losers 1vN by remaining seed.
    """
    play_in_byes = play_in_byes_count(config)
    if play_in_byes <= 0 or tree != "L" or _is_full_split_entry(config):
        return False

    limit = play_in_byes // 2
    lr_round = 1
    reseed_key = _losers_round_reseed_key(tree, lr_round)
    state = _me_state(config)
    reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
    if reseed_key in reseeded_rounds:
        return False

    slot_winners = state.get("slot_winners", {})
    slot_teams = state.setdefault("slot_teams", {})
    lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
    play_in_lr_slots = lr_slots[limit:]
    if not play_in_lr_slots or any(slot_key in slot_winners for slot_key in play_in_lr_slots):
        return False

    _, play_in_wr1_slots = _play_in_wr1_slot_groups(blueprint, play_in_byes=play_in_byes)
    drop_losers = _losers_from_completed_slots(state, slot_winners, play_in_wr1_slots)
    if drop_losers is None or len(drop_losers) != len(play_in_wr1_slots):
        return False

    pool_teams = [db.get(Team, team_id) for team_id in drop_losers]
    if any(team is None for team in pool_teams):
        return False

    ordered = order_teams_for_reseed(db, stage, pool_teams, config, seeding=seeding)
    pairings = standard_bracket_pairings(ordered)
    if len(pairings) != len(play_in_lr_slots):
        return False

    for lr_key in play_in_lr_slots:
        slot_teams.pop(lr_key, None)
    for lr_key, (team_a, team_b) in zip(play_in_lr_slots, pairings):
        slot_teams[lr_key] = [team_a.id, team_b.id]

    reseeded_rounds.add(reseed_key)
    state["losers_reseeded_rounds"] = sorted(reseeded_rounds)
    _save_stage_config(stage, config)
    return True


def _maybe_apply_play_in_losers_r2_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    tree: str,
    seeding,
) -> bool:
    """Pair losers R2 when play-in byes vacate half of L-R1.

    Top-half L-R2 slots get a lone W-R2 drop-in (auto-advanced). Bottom-half
    slots reseed L-R1 survivors with W-R2 drops 1vN by remaining seed.
    """
    play_in_byes = play_in_byes_count(config)
    if play_in_byes <= 0 or tree != "L" or _is_full_split_entry(config):
        return False

    limit = play_in_byes // 2
    lr_round = 2
    reseed_key = _losers_round_reseed_key(tree, lr_round)
    state = _me_state(config)
    reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
    if reseed_key in reseeded_rounds:
        return False

    slot_winners = state.get("slot_winners", {})
    slot_teams = state.setdefault("slot_teams", {})
    lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
    if not lr_slots or any(slot_key in slot_winners for slot_key in lr_slots):
        return False

    l1_slots = _sorted_tree_round_slots(blueprint, tree, 1)[limit:]
    l1_winners = _winners_from_completed_slots(slot_winners, l1_slots)
    w2_slots = _sorted_tree_round_slots(blueprint, "W", 2)
    w2_losers = _losers_from_completed_slots(state, slot_winners, w2_slots)
    if l1_winners is None or w2_losers is None:
        return False
    if len(l1_winners) != limit or len(w2_losers) != len(w2_slots):
        return False

    for index in range(limit):
        lr_key = lr_slots[index]
        slot_teams.pop(lr_key, None)
        slot_teams[lr_key] = [w2_losers[index], None]

    pool_ids = list(l1_winners) + list(w2_losers[limit : limit + limit])
    pool_teams = [db.get(Team, team_id) for team_id in pool_ids]
    if any(team is None for team in pool_teams):
        return False

    ordered = order_teams_for_reseed(db, stage, pool_teams, config, seeding=seeding)
    pairings = standard_bracket_pairings(ordered)
    play_in_lr_slots = lr_slots[limit : limit + limit]
    if len(pairings) != len(play_in_lr_slots):
        return False

    for lr_key in play_in_lr_slots:
        slot_teams.pop(lr_key, None)
    for lr_key, (team_a, team_b) in zip(play_in_lr_slots, pairings):
        slot_teams[lr_key] = [team_a.id, team_b.id]

    reseeded_rounds.add(reseed_key)
    state["losers_reseeded_rounds"] = sorted(reseeded_rounds)
    _save_stage_config(stage, config)
    return True


def _clear_losers_reseed_slot_state(
    state: dict[str, Any],
    config: dict[str, Any],
    slot_keys: list[str],
) -> None:
    """Remove fixed-tree losers results so a round can be re-paired by seed."""
    slot_teams = state.setdefault("slot_teams", {})
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})
    for slot_key in slot_keys:
        slot_teams.pop(slot_key, None)
        slot_winners.pop(slot_key, None)
        series_wins.pop(slot_key, None)


def _delete_bracket_slot_games(db: Session, stage: TournamentStage, slot_keys: list[str]) -> None:
    """Remove persisted games for bracket slots so they can be replayed after reseed."""
    if not slot_keys:
        return
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot.in_(slot_keys),
            )
        )
    ).all()
    purge_games(db, {tournament_game.game_id for tournament_game in tournament_games})


def _sync_slot_state_from_games(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """Rebuild slot_teams, series_wins, and slot_winners from completed bracket games."""
    state = _me_state(config)
    slot_teams = state.setdefault("slot_teams", {})
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})

    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot.isnot(None))
        )
    ).all()
    by_slot: dict[str, list[TournamentGame]] = {}
    for row in tournament_games:
        by_slot.setdefault(row.bracket_slot, []).append(row)

    for slot_key, rows in by_slot.items():
        slot = blueprint.slots.get(slot_key)
        if slot is None:
            continue
        if _compact_full_split_unused_slot(state, slot_key):
            continue
        series_length = _slot_series_length(config, slot)
        wins: dict[str, int] = {}
        teams: set[int] = set()
        for row in sorted(rows, key=lambda item: item.series_game_number or 0):
            game = db.get(Game, row.game_id)
            if game is None:
                continue
            teams.add(game.home_team_id)
            teams.add(game.away_team_id)
            if game.status != "final":
                continue
            winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            wins[str(winner_id)] = wins.get(str(winner_id), 0) + 1

        if len(teams) < 2:
            continue
        ordered_teams = sorted(teams)
        existing = slot_teams.get(slot_key)
        # Keep the existing (seed-ordered) pair when it already reflects the
        # played games; only rebuild when the slot is missing or inconsistent.
        if (
            not existing
            or existing[0] is None
            or existing[1] is None
            or {existing[0], existing[1]} != teams
        ):
            slot_teams[slot_key] = [ordered_teams[0], ordered_teams[1]]
        if wins:
            series_wins[slot_key] = wins
        if wins and _series_decided(wins, series_length):
            slot_winners[slot_key] = int(max(wins, key=wins.get))


def _losers_round_pairings_match_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    tree: str,
    lr_round: int,
    state: dict[str, Any],
    slot_winners: dict[str, int],
    seeding,
) -> bool:
    """Return True when a completed losers round already uses 1vN reseed pairings."""
    lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
    active_slots = [
        slot_key
        for slot_key in lr_slots
        if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) > 0
    ]
    if not active_slots or not all(slot_key in slot_winners for slot_key in active_slots):
        return False

    team_ids = _collect_team_ids_for_losers_round_reseed(
        blueprint,
        tree=tree,
        lr_round=lr_round,
        state=state,
        slot_winners=slot_winners,
    )
    if team_ids is None:
        return False

    teams = [db.get(Team, team_id) for team_id in team_ids]
    if any(team is None for team in teams):
        return False

    ordered = order_teams_for_reseed(db, stage, teams, config, seeding=seeding)
    full_slots = [
        slot_key
        for slot_key in lr_slots
        if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) == 2
    ]
    bye_slots = [
        slot_key
        for slot_key in lr_slots
        if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) == 1
    ]
    if len(ordered) != len(full_slots) * 2 + len(bye_slots):
        return False

    slot_teams = state.get("slot_teams", {})
    if full_slots:
        expected_pairings = standard_bracket_pairings(ordered[: len(full_slots) * 2])
        if len(expected_pairings) != len(full_slots):
            return False
        for slot_key, (team_a, team_b) in zip(full_slots, expected_pairings):
            actual = slot_teams.get(slot_key)
            if not actual or actual[0] is None or actual[1] is None:
                return False
            if {actual[0], actual[1]} != {team_a.id, team_b.id}:
                return False
    for slot_key, team in zip(bye_slots, ordered[len(full_slots) * 2 :]):
        if slot_winners.get(slot_key) != team.id:
            return False
    return True


def _clear_stale_losers_round_results(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    tree: str,
    from_round: int,
) -> None:
    """Clear fixed-tree losers results from a round onward so 1vN reseed can replay them."""
    reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
    max_round = _max_losers_round(blueprint, tree)
    for lr_round in range(from_round, max_round + 1):
        lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
        if not lr_slots:
            continue
        _clear_losers_reseed_slot_state(state, config, lr_slots)
        _delete_bracket_slot_games(db, stage, lr_slots)
        reseeded_rounds.discard(_losers_round_reseed_key(tree, lr_round))
    state["losers_reseeded_rounds"] = sorted(reseeded_rounds)


def _maybe_apply_losers_round_reseed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """When reseed_each_round is on, pair losers-bracket entrants 1vN by remaining seed."""
    seeding = parse_bracket_seeding_config(config)
    if not seeding.reseed_each_round:
        return

    state = _me_state(config)
    slot_winners = state.get("slot_winners", {})
    reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
    slot_teams = state.setdefault("slot_teams", {})

    for tree in _loser_trees(blueprint):
        max_round = _max_losers_round(blueprint, tree)
        if play_in_byes_count(config) > 0:
            _apply_and_sync_config(
                stage,
                config,
                lambda: _maybe_apply_play_in_losers_r1_reseed(
                    db, stage, blueprint, config, tree=tree, seeding=seeding,
                ),
            )
            state = _me_state(config)
            slot_winners = state.get("slot_winners", {})
            reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
            slot_teams = state.setdefault("slot_teams", {})
            _apply_and_sync_config(
                stage,
                config,
                lambda: _maybe_apply_play_in_losers_r2_reseed(
                    db, stage, blueprint, config, tree=tree, seeding=seeding,
                ),
            )
            state = _me_state(config)
            slot_winners = state.get("slot_winners", {})
            reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])
            slot_teams = state.setdefault("slot_teams", {})
        for lr_round in range(1, max_round + 1):
            reseed_key = _losers_round_reseed_key(tree, lr_round)
            if reseed_key in reseeded_rounds:
                continue
            if (
                play_in_byes_count(config) > 0
                and lr_round in {1, 2}
                and tree == "L"
                and not _is_full_split_entry(config)
            ):
                continue

            lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
            if not lr_slots:
                continue
            active_lr_slots = [
                slot_key
                for slot_key in lr_slots
                if _slot_feed_capacity(blueprint.slots[slot_key], blueprint) > 0
            ]
            if active_lr_slots and all(slot_key in slot_winners for slot_key in active_lr_slots):
                if reseed_key in reseeded_rounds:
                    continue
                if _losers_round_pairings_match_reseed(
                    db,
                    stage,
                    blueprint,
                    config,
                    tree=tree,
                    lr_round=lr_round,
                    state=state,
                    slot_winners=slot_winners,
                    seeding=seeding,
                ):
                    reseeded_rounds.add(reseed_key)
                    continue
                _clear_stale_losers_round_results(
                    db,
                    stage,
                    blueprint,
                    config,
                    state,
                    tree=tree,
                    from_round=lr_round,
                )
                slot_winners = state.get("slot_winners", {})
                reseeded_rounds = set(state.get("losers_reseeded_rounds") or [])

            team_ids = _collect_team_ids_for_losers_round_reseed(
                blueprint,
                tree=tree,
                lr_round=lr_round,
                state=state,
                slot_winners=slot_winners,
            )
            if team_ids is None:
                continue

            teams = [db.get(Team, team_id) for team_id in team_ids]
            if any(team is None for team in teams):
                continue

            ordered = order_teams_for_reseed(db, stage, teams, config, seeding=seeding)
            if not _place_losers_reseed_teams(
                db,
                stage,
                blueprint,
                config,
                lr_slots=lr_slots,
                ordered_teams=ordered,
                state=state,
            ):
                continue

            reseeded_rounds.add(reseed_key)

    if reseeded_rounds != set(state.get("losers_reseeded_rounds") or []):
        state["losers_reseeded_rounds"] = sorted(reseeded_rounds)
        _save_stage_config(stage, config)


def _wr2_has_invalid_play_in_pairings(
    state: dict[str, Any],
    slot_winners: dict[str, int],
    slot_teams: dict[str, list],
    *,
    bye_slots: list[str],
    play_in_slots: list[str],
    play_in_byes: int,
) -> bool:
    """Detect W-R2 matchups where two bye teams or two play-in teams were paired.

    This means play-in reseed was skipped or failed and quarterfinals are wrong.
    """
    bye_ids = {slot_winners.get(slot_key) for slot_key in bye_slots[:play_in_byes]}
    play_in_ids = {slot_winners.get(slot_key) for slot_key in play_in_slots[:play_in_byes]}
    bye_ids.discard(None)
    play_in_ids.discard(None)
    for index in range(1, play_in_byes + 1):
        teams = slot_teams.get(f"W-R2-M{index}")
        if not teams or teams[0] is None or teams[1] is None:
            continue
        pair = {teams[0], teams[1]}
        if pair <= bye_ids or pair <= play_in_ids:
            return True
    return False


def repair_play_in_wr2_if_unreseeded(db: Session, stage: TournamentStage, blueprint: BracketBlueprint, config: dict[str, Any]) -> bool:
    """Reset winners R2 when play-in reseed was skipped so quarterfinals can be replayed correctly.

    Deletes W-R2 games and clears W-R2 results, then re-applies play-in reseed.
    """
    play_in_byes = ensure_play_in_config(config)
    if play_in_byes <= 0:
        return False

    state = _me_state(config)
    slot_winners = state.get("slot_winners", {})
    slot_teams = state.get("slot_teams", {})
    bye_slots, play_in_slots = _play_in_wr1_slot_groups(blueprint, play_in_byes=play_in_byes)
    # Full split-entry brackets have no play-in half of W-R1: W-R2 is paired by
    # the winners-round reseed, so the play-in W-R2 repair must never fire.
    if len(bye_slots) < play_in_byes or len(play_in_slots) < play_in_byes:
        return False
    required_wr1 = bye_slots[:play_in_byes] + play_in_slots[:play_in_byes]
    if not all(slot_key in slot_winners for slot_key in required_wr1):
        return False

    wr2_slots = _sorted_wr2_slots(blueprint)
    if any(slot_key.startswith("W-R3-") for slot_key in slot_winners):
        return False

    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot.in_(wr2_slots))
        )
    ).all()
    needs_repair = not state.get("play_in_reseed_applied") or _wr2_has_invalid_play_in_pairings(
        state,
        slot_winners,
        slot_teams,
        bye_slots=bye_slots,
        play_in_slots=play_in_slots,
        play_in_byes=play_in_byes,
    )
    if not needs_repair:
        return False
    if not tournament_games and not any(slot_key in slot_winners for slot_key in wr2_slots):
        return False

    series_wins = config.setdefault("series_wins", {})
    state["play_in_reseed_applied"] = False
    for slot_key in wr2_slots:
        slot_winners.pop(slot_key, None)
        series_wins.pop(slot_key, None)
        state.setdefault("slot_teams", {}).pop(slot_key, None)

    purge_games(db, {tournament_game.game_id for tournament_game in tournament_games})

    _maybe_apply_play_in_reseed(db, stage, blueprint, config)
    if not state.get("play_in_reseed_applied"):
        return False

    _save_stage_config(stage, config)
    db.flush()
    return True


# -----------------------------------------------------------------------------
# Participant Resolution
# -----------------------------------------------------------------------------


def _resolve_source(
    source: ParticipantSource,
    *,
    state: dict[str, Any],
    slot_winners: dict[str, int],
) -> int | None:
    """Look up the team id for one side of a match from its ParticipantSource."""
    if source.kind == "none":
        return None
    if source.kind == "seed":
        return None
    if source.kind == "winner" and source.slot:
        if _compact_full_split_unused_slot(state, source.slot):
            return None
        return slot_winners.get(source.slot)
    if source.kind == "loser" and source.slot:
        teams = state.get("slot_teams", {}).get(source.slot)
        winner = slot_winners.get(source.slot)
        if not teams or winner is None:
            return None
        return teams[0] if teams[1] == winner else teams[1]
    return None


def _resolve_slot_participants(
    slot: BracketSlotDef,
    *,
    state: dict[str, Any],
    slot_winners: dict[str, int],
    reseed_each_round: bool = False,
    play_in_byes: int = 0,
) -> tuple[int | None, int | None]:
    """Determine the two teams that should play in a bracket slot right now.

    Uses pre-set slot_teams when reseed or play-in logic has already placed
    teams. Otherwise walks the bracket tree via _resolve_source.
    """
    slot_teams = state.setdefault("slot_teams", {})
    if _compact_full_split_unused_slot(state, slot.key):
        slot_teams[slot.key] = [None, None]
        return None, None
    current = slot_teams.get(slot.key, [None, None])
    winners_reseeded = set(state.get("winners_reseeded_rounds") or [])
    losers_reseeded = set(state.get("losers_reseeded_rounds") or [])

    if reseed_each_round and slot.tree.startswith("L"):
        if _losers_round_reseed_key(slot.tree, slot.round) in losers_reseeded:
            if current[0] is not None and current[1] is not None:
                return current[0], current[1]
            # Split-entry / reseed bye seats keep a lone opener until bye processing.
            if current[0] is not None or current[1] is not None:
                return current[0], current[1]
        return None, None

    if reseed_each_round and slot.tree == "W" and slot.round > 1:
        if play_in_byes > 0 and slot.round == 2 and state.get("play_in_reseed_applied"):
            if current[0] is not None and current[1] is not None:
                return current[0], current[1]
        if slot.round in winners_reseeded:
            if current[0] is not None and current[1] is not None:
                return current[0], current[1]
        return None, None

    if not reseed_each_round:
        if state.get("play_in_reseed_applied") and slot.key.startswith("W-R2-M"):
            if current[0] is not None and current[1] is not None:
                return current[0], current[1]
        if state.get("full_split_wr2_paired") and slot.tree == "W" and int(slot.round) == 2:
            return current[0], current[1]
        if _compact_full_split_owns_slot(state, slot.key):
            return current[0], current[1]

        tree_a = _resolve_source(slot.source_a, state=state, slot_winners=slot_winners)
        tree_b = _resolve_source(slot.source_b, state=state, slot_winners=slot_winners)
        if tree_a is not None and tree_b is not None:
            slot_teams[slot.key] = [tree_a, tree_b]
            return tree_a, tree_b

        # Runtime-filled GF series (DE reset / TE rematch vs W) use source "none".
        # Keep queued slot_teams instead of overwriting with empty tree resolution.
        if current[0] is not None and current[1] is not None:
            return current[0], current[1]

        if slot.tree == "W" and slot.round == 1:
            if current[0] is not None and current[1] is not None:
                return current[0], current[1]
            team_a = current[0] if current[0] is not None else tree_a
            team_b = current[1] if current[1] is not None else tree_b
            slot_teams[slot.key] = [team_a, team_b]
            return team_a, team_b

        # Preserve split-entry openers (incl. one-team bye seats) when tree
        # feeders are still empty (e.g. W-R1 byes produce no L1 losers).
        if (
            state.get("split_entry_losers_seeded")
            and slot.tree.startswith("L")
            and int(slot.round) == 1
            and (current[0] is not None or current[1] is not None)
        ):
            return current[0], current[1]

        slot_teams[slot.key] = [tree_a, tree_b]
        return tree_a, tree_b

    if current[0] is not None and current[1] is not None:
        if state.get("play_in_reseed_applied") and slot.key.startswith("W-R2-M"):
            return current[0], current[1]
        if slot.tree == "W" and slot.round in winners_reseeded:
            return current[0], current[1]
        if slot.tree.startswith("L") and _losers_round_reseed_key(slot.tree, slot.round) in losers_reseeded:
            return current[0], current[1]
    team_a = current[0] if current[0] is not None else _resolve_source(slot.source_a, state=state, slot_winners=slot_winners)
    team_b = current[1] if current[1] is not None else _resolve_source(slot.source_b, state=state, slot_winners=slot_winners)
    slot_teams[slot.key] = [team_a, team_b]
    return team_a, team_b


# -----------------------------------------------------------------------------
# Game Scheduling and Series Tracking
# -----------------------------------------------------------------------------


def _series_decided(wins: dict[str, int], series_length: int) -> bool:
    """Return True when one team has enough wins to clinch the series."""
    return max(wins.values(), default=0) > series_length // 2


def _schedule_slot_games(
    db: Session,
    stage: TournamentStage,
    *,
    slot_key: str,
    team_a_id: int,
    team_b_id: int,
    wave_number: int,
    series_length: int,
    config: dict[str, Any],
) -> list[TournamentGame]:
    """Create the next scheduled game(s) for a bracket slot if the series is not over."""
    series_wins = config.setdefault("series_wins", {})
    slot_meta = config.setdefault("slot_meta", {})
    wins = series_wins.setdefault(slot_key, {str(team_a_id): 0, str(team_b_id): 0})
    slot_meta[slot_key] = {"higher_seed_id": team_a_id, "lower_seed_id": team_b_id}

    if _series_decided(wins, series_length):
        return []

    existing = list(
        db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot == slot_key)
            ).order_by(TournamentGame.id)
        ).all()
    )
    # Already-scheduled (or in-progress) games must be returned so the wave
    # simulator can finish them. Returning [] here left Olympics R2 with 128
    # scheduled games that every next-event skipped (games: 0 forever).
    pending_existing: list[TournamentGame] = []
    for row in existing:
        game = db.get(Game, row.game_id) if row.game_id is not None else None
        if game is not None and game.status != "final":
            pending_existing.append(row)
    if pending_existing:
        return pending_existing

    existing_count = len(existing)
    series_game_number = existing_count + 1
    if series_game_number > series_length:
        return []

    home_id, away_id = home_team_id_for_series_game(
        higher_seed_team_id=team_a_id,
        lower_seed_team_id=team_b_id,
        game_number=series_game_number,
        series_length=series_length,
        pattern=config.get("series_home_pattern"),
    )
    game = Game(
        league_id=None,
        tournament_id=stage.tournament_id,
        home_team_id=home_id,
        away_team_id=away_id,
        date=_stage_date(stage, wave_number),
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
    tournament_game = TournamentGame(
        stage_id=stage.id,
        group_id=None,
        bracket_slot=slot_key,
        game_id=game.id,
        series_game_number=series_game_number if series_length > 1 else None,
        round_number=wave_number,
        home_team_id=home_id,
        away_team_id=away_id,
    )
    db.add(tournament_game)
    db.flush()
    return [tournament_game]


# -----------------------------------------------------------------------------
# Loser Routing and Series Results
# -----------------------------------------------------------------------------


def _route_loser_to_next_bracket(
    *,
    from_slot_key: str,
    loser_id: int,
    blueprint: BracketBlueprint,
    state: dict[str, Any],
    reseed_each_round: bool = False,
) -> None:
    """Send a losing team into the losers bracket slot wired by loser_to.

    Skipped when reseed_each_round is on — losers rounds get re-paired instead.
    """
    from_slot = blueprint.slots.get(from_slot_key)
    if from_slot is None or from_slot.loser_to is None:
        return
    target_key = from_slot.loser_to
    target = blueprint.slots.get(target_key)
    if target is None:
        return
    if reseed_each_round and target.tree.startswith("L"):
        return
    if _compact_full_split_owns_slot(state, target_key):
        return
    # Hold quarterfinal losers until the compact middle round is paired, so a
    # finished series cannot seat a partial drop round that later gets reseated.
    if (
        str(target_key).startswith("L1-R2-")
        and state.get("full_split_wr2_paired")
        and not state.get("full_split_l1_r2_paired")
    ):
        return
    if (
        str(target_key).startswith("L2-R2-")
        and state.get("full_split_l1_r1_paired")
        and not state.get("full_split_l2_r2_paired")
    ):
        return
    if (
        str(target_key).startswith("L2-R3-")
        and state.get("full_split_l1_r2_paired")
        and not state.get("full_split_l2_r3_paired")
    ):
        return
    parts = str(target_key).split("-")
    if len(parts) >= 2 and parts[0] in {"L1", "L2", "W"} and parts[1].startswith("R"):
        round_number = int(parts[1][1:])
        if (
            (parts[0] == "L1" and round_number >= 3)
            or (parts[0] == "L2" and round_number >= 4)
            or (parts[0] == "W" and round_number >= 3)
        ) and f"{parts[0]}-R{round_number}" not in _compact_paired_rounds(state):
            if state.get("full_split_l1_r1_paired"):
                return
    target_teams = state.setdefault("slot_teams", {}).setdefault(target_key, [None, None])
    if target.source_a.kind == "loser" and target.source_a.slot == from_slot_key:
        target_teams[0] = loser_id
    if target.source_b.kind == "loser" and target.source_b.slot == from_slot_key:
        target_teams[1] = loser_id


def _record_bracket_series_loser(
    db: Session,
    stage: TournamentStage,
    config: dict[str, Any],
    loser_id: int | None,
) -> None:
    """Increment a team's loss count and mark them eliminated when limit is hit."""
    if loser_id is None:
        return
    loss_limit = _elimination_loss_limit(stage.format)
    if loss_limit is None:
        _set_entry_status(db, stage.id, loser_id, "eliminated")
        return
    loss_counts = config.setdefault("loss_counts", {})
    loss_counts[str(loser_id)] = loss_counts.get(str(loser_id), 0) + 1
    if loss_counts[str(loser_id)] >= loss_limit:
        _set_entry_status(db, stage.id, loser_id, "eliminated")


def _apply_series_result(
    db: Session,
    stage: TournamentStage,
    *,
    slot: BracketSlotDef,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
) -> None:
    """Record the series winner, route the loser, and update elimination status."""
    series_wins = config.setdefault("series_wins", {})
    wins = series_wins.get(slot.key, {})
    if not wins:
        return
    winner_id = int(max(wins, key=wins.get))
    loser_id = None
    teams = state.get("slot_teams", {}).get(slot.key)
    if teams:
        loser_id = teams[1] if teams[0] == winner_id else teams[0]

    state.setdefault("slot_winners", {})[slot.key] = winner_id

    # Double-elim GF-M1: defer loss accounting so a losers-side win can force GF-M2 reset.
    if slot.tree == "GF" and slot.match == 1 and stage.format == "double_elim":
        return

    if slot.tree == "GF":
        # Grand-final series always count as a loss; no losers-bracket drop target.
        _record_bracket_series_loser(db, stage, config, loser_id)
        if stage.format == "triple_elim":
            _advance_triple_elim_finals_after_series(
                db,
                stage,
                blueprint,
                config,
                state,
                completed_slot_key=slot.key,
                winner_id=winner_id,
                loser_id=loser_id,
            )
        return

    if slot.loser_to and loser_id is not None:
        seeding = parse_bracket_seeding_config(config)
        _route_loser_to_next_bracket(
            from_slot_key=slot.key,
            loser_id=loser_id,
            blueprint=blueprint,
            state=state,
            reseed_each_round=seeding.reseed_each_round,
        )
    _record_bracket_series_loser(db, stage, config, loser_id)


def _set_entry_status(db: Session, stage_id: int, team_id: int, status: str) -> None:
    """Update a tournament entry's status (active, eliminated, champion, etc.)."""
    entry = db.scalar(
        select(TournamentEntry).where(and_(TournamentEntry.stage_id == stage_id, TournamentEntry.team_id == team_id))
    )
    if entry is not None:
        entry.status = status


def _entry_seed_map(db: Session, stage: TournamentStage) -> dict[int, int]:
    """Map seed number → team_id for all participating entries."""
    entries = _bracket_stage_entries(db, stage)
    return {
        entry.seed or index + 1: entry.team_id
        for index, entry in enumerate(sorted(entries, key=lambda row: row.seed or 999))
    }


def _winners_bracket_seed_map(seed_map: dict[int, int], config: dict[str, Any]) -> dict[int, int]:
    """Seed map for winners-bracket bye detection (excludes losers-band seeds)."""
    winners_seeds = split_entry_winners_seeds(config)
    if winners_seeds <= 0:
        return seed_map
    return {seed: team_id for seed, team_id in seed_map.items() if seed <= winners_seeds}


def _seed_missing(
    source: ParticipantSource,
    seed_map: dict[int, int],
    *,
    winners_seeds: int = 0,
    full_split: bool = False,
) -> bool:
    """True when a seed slot has no team because the bracket is not full.

    Full split-entry losers-band seeds (seed > winners_seeds) also count as
    missing from winners-bracket slots — they open in L-R1 instead. Legacy
    24-team play-in brackets still place those seeds into W-R1.
    """
    if source.kind != "seed" or source.seed is None:
        return False
    if full_split and winners_seeds > 0 and source.seed > winners_seeds:
        return True
    return source.seed not in seed_map


# -----------------------------------------------------------------------------
# Bye and Auto-Advance Processing
# -----------------------------------------------------------------------------


def _source_permanently_empty(
    source: ParticipantSource,
    blueprint: BracketBlueprint,
    *,
    seed_map: dict[int, int],
    winners_seeds: int = 0,
    full_split: bool = False,
    config: dict[str, Any] | None = None,
) -> bool:
    """True when a slot side can never receive a team (none / missing feeder / missing seed)."""
    if not _direct_source_live(source, blueprint):
        return True
    if source.kind in {"winner", "loser"} and source.slot:
        feeder = blueprint.slots[source.slot]
        if _slot_is_structurally_vacated(feeder, blueprint):
            return True
        if config is not None and _full_split_dead_winners_feeder(source.slot, blueprint, config):
            return True
        if config is not None and is_full_split_vacated_drop_slot(source.slot, blueprint, config):
            return True
        if config is not None and _compact_full_split_unused_slot(_me_state(config), source.slot):
            return True
        if source.kind == "loser" and config is not None and _slot_produced_no_loser(source.slot, _me_state(config)):
            return True
    return _seed_missing(source, seed_map, winners_seeds=winners_seeds, full_split=full_split)


def _process_bye_slots(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    wave_slots: list[str],
    seed_map: dict[int, int],
) -> None:
    """Auto-advance a lone team when the opponent side can never be filled.

    Covers opening-seed byes, triple-elim L2 slots with a missing L1 feeder,
    and reseed-placed one-team bye slots.
    """
    state = _me_state(config)
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})
    winners_seeds = split_entry_winners_seeds(config)
    full_split = _is_full_split_entry(config)
    bye_seed_map = _winners_bracket_seed_map(seed_map, config) if full_split else seed_map
    losers_reseeded = set(state.get("losers_reseeded_rounds") or [])

    for slot_key in wave_slots:
        if slot_key in slot_winners:
            continue
        slot = blueprint.slots.get(slot_key)
        if slot is None:
            continue
        if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=state.get("slot_teams")):
            continue
        if _compact_full_split_unused_slot(state, slot_key):
            continue
        # Do not auto-advance middle one-team seats. Compact pairing turns those
        # eight pool runners-up into real Middle Round 1 series.
        if (
            _full_split_compact_active(blueprint, config)
            and slot.tree == "L1"
            and int(slot.round) == 1
            and not state.get("full_split_l1_r1_paired")
        ):
            continue
        if (
            _full_split_compact_active(blueprint, config)
            and slot.tree == "L1"
            and int(slot.round) == 2
            and not state.get("full_split_l1_r2_paired")
        ):
            continue
        if (
            _full_split_compact_active(blueprint, config)
            and slot.tree == "L1"
            and int(slot.round) == 2
            and state.get("full_split_l1_r2_paired")
        ):
            drop_slots = [
                drop_key
                for drop_key, pair in (state.get("slot_teams") or {}).items()
                if str(drop_key).startswith("L1-R2-")
                and pair
                and pair[0] is not None
                and pair[1] is not None
            ]
            if drop_slots and not all(drop_key in slot_winners for drop_key in drop_slots):
                continue
        if (
            _full_split_compact_active(blueprint, config)
            and slot.tree == "L2"
            and int(slot.round) == 2
            and not state.get("full_split_l2_r2_paired")
        ):
            continue
        # Do not auto-advance L2-R1 winners through the old tree before compact
        # Losers Round 3 is paired. That phantom bye is how an eliminated team
        # later reappears in Losers Round 4.
        if (
            _full_split_compact_active(blueprint, config)
            and slot.tree == "L2"
            and int(slot.round) == 3
            and not state.get("full_split_l2_r3_paired")
        ):
            continue
        if (
            _full_split_compact_active(blueprint, config)
            and state.get("full_split_l1_r1_paired")
            and (
                (slot.tree == "L1" and int(slot.round) >= 3)
                or (slot.tree == "L2" and int(slot.round) >= 4)
                or (slot.tree == "W" and int(slot.round) >= 3)
            )
            and _compact_round_key(slot.tree, int(slot.round)) not in _compact_paired_rounds(state)
        ):
            continue
        teams = state.get("slot_teams", {}).get(slot_key, [None, None])
        team_a, team_b = teams[0], teams[1]
        if team_a is None and team_b is None:
            continue
        if team_a is not None and team_b is not None:
            continue
        missing_a = team_a is None and _source_permanently_empty(
            slot.source_a,
            blueprint,
            seed_map=bye_seed_map,
            winners_seeds=winners_seeds,
            full_split=full_split,
            config=config,
        )
        missing_b = team_b is None and _source_permanently_empty(
            slot.source_b,
            blueprint,
            seed_map=bye_seed_map,
            winners_seeds=winners_seeds,
            full_split=full_split,
            config=config,
        )
        reseed_bye = (
            slot.tree.startswith("L")
            and _losers_round_reseed_key(slot.tree, slot.round) in losers_reseeded
        )
        split_entry_opener_bye = (
            bool(state.get("split_entry_losers_seeded"))
            and slot.tree.startswith("L")
            and int(slot.round) == 1
            and not (
                _full_split_compact_active(blueprint, config)
                and slot.tree == "L1"
            )
        )
        compact_middle_drops_done = all(
            slot_key in slot_winners
            for slot_key, pair in (state.get("slot_teams") or {}).items()
            if str(slot_key).startswith("L1-R2-")
            and pair
            and pair[0] is not None
            and pair[1] is not None
        )
        compact_round_series_done = all(
            other_key in slot_winners
            for other_key, pair in (state.get("slot_teams") or {}).items()
            if str(other_key).startswith(f"{slot.tree}-R{int(slot.round)}-")
            and pair
            and pair[0] is not None
            and pair[1] is not None
        )
        compact_drop_bye = (
            _full_split_compact_active(blueprint, config)
            and (
                (
                    slot.tree == "L1"
                    and int(slot.round) == 2
                    and state.get("full_split_l1_r2_paired")
                    and compact_middle_drops_done
                )
                or (slot.tree == "L2" and int(slot.round) == 2 and state.get("full_split_l2_r2_paired"))
                or (
                    _compact_round_key(slot.tree, int(slot.round)) in _compact_paired_rounds(state)
                    and compact_round_series_done
                )
            )
        )
        if (
            not missing_a
            and not missing_b
            and not reseed_bye
            and not split_entry_opener_bye
            and not compact_drop_bye
        ):
            continue
        winner_id = team_a if team_a is not None else team_b
        series_length = _slot_series_length(config, slot)
        series_wins[slot_key] = {str(winner_id): series_length // 2 + 1}
        _apply_series_result(db, stage, slot=slot, blueprint=blueprint, config=config, state=state)


def _process_play_in_loser_byes(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    *,
    wave_slots: list[str],
) -> None:
    """Auto-advance a lone losers-bracket team when the play-in bye side never feeds an opponent.

    Mirrors winners-side byes: if only one team sits in an L-R2 slot because
    the paired W-R1 bye match produced no loser, that team advances automatically.
    """
    play_in_byes = play_in_byes_count(config)
    if play_in_byes <= 0 or _is_full_split_entry(config):
        return

    state = _me_state(config)
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})
    match_limit = play_in_byes // 2

    for slot_key in wave_slots:
        if not slot_key.startswith("L-R2-M") or slot_key in slot_winners:
            continue
        match_index = int(slot_key.rsplit("-M", 1)[1])
        if match_index > match_limit:
            continue
        slot = blueprint.slots.get(slot_key)
        if slot is None:
            continue
        teams = state.get("slot_teams", {}).get(slot_key, [None, None])
        team_a, team_b = teams[0], teams[1]
        if team_a is None and team_b is None:
            continue
        if team_a is not None and team_b is not None:
            continue
        winner_id = team_a if team_a is not None else team_b
        series_length = _slot_series_length(config, slot)
        series_wins[slot_key] = {str(winner_id): series_length // 2 + 1}
        _apply_series_result(db, stage, slot=slot, blueprint=blueprint, config=config, state=state)


def _process_completed_slots(db: Session, stage: TournamentStage, blueprint: BracketBlueprint, config: dict[str, Any]) -> None:
    """Promote any decided-but-unrecorded series into slot_winners and route losers."""
    state = _me_state(config)
    slot_winners = state.setdefault("slot_winners", {})
    for slot_key, wins in list(config.get("series_wins", {}).items()):
        slot = blueprint.slots.get(slot_key)
        if slot is None or slot_key in slot_winners:
            continue
        series_length = _slot_series_length(config, slot)
        if not _series_decided(wins, series_length):
            continue
        _apply_series_result(db, stage, slot=slot, blueprint=blueprint, config=config, state=state)


def _repair_unrouted_series_losers(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """Place drop-bracket losers when a series was decided without slot_teams.

    Wave advancement can leave slot_winners populated while slot_teams was
    cleared (e.g. blueprint regenerate). Loser resolution then fails and the
    calendar sticks. Rebuild participants from games first, then route any
    loser that is not yet sitting in its loser_to slot.
    """
    _sync_slot_state_from_games(db, stage, blueprint, config)
    state = _me_state(config)
    slot_winners = state.get("slot_winners") or {}
    slot_teams = state.setdefault("slot_teams", {})
    seeding = parse_bracket_seeding_config(config)
    reseed_each_round = _effective_reseed_each_round(config)
    for slot_key, winner_id in list(slot_winners.items()):
        slot = blueprint.slots.get(slot_key)
        if slot is None or not slot.loser_to:
            continue
        teams = slot_teams.get(slot_key)
        if not teams or winner_id not in teams:
            continue
        loser_id = teams[1] if teams[0] == winner_id else teams[0]
        if loser_id is None:
            continue
        target_teams = slot_teams.get(slot.loser_to) or [None, None]
        if loser_id in target_teams:
            continue
        _route_loser_to_next_bracket(
            from_slot_key=slot_key,
            loser_id=int(loser_id),
            blueprint=blueprint,
            state=state,
            reseed_each_round=reseed_each_round,
        )


# -----------------------------------------------------------------------------
# Wave Progress Tracking
# -----------------------------------------------------------------------------


def _current_wave_slots(blueprint: BracketBlueprint, config: dict[str, Any]) -> list[str]:
    """Return the list of slot keys in the current wave."""
    state = _me_state(config)
    wave_index = int(state.get("current_wave_index", 0))
    waves = config.get("me_waves") or blueprint.waves
    if wave_index >= len(waves):
        return []
    return list(waves[wave_index])


def _live_two_team_slot(slot_teams: dict[str, Any], slot_key: str) -> bool:
    """True when this slot currently seats two clubs that can play a series."""
    teams = slot_teams.get(slot_key)
    return bool(teams) and teams[0] is not None and teams[1] is not None


def _wave_complete(blueprint: BracketBlueprint, config: dict[str, Any], wave_slots: list[str]) -> bool:
    """Return True when every match in the wave has a decided winner (or is vacated).

    Compact-unused / vacated skip flags must not hide a live two-team series that
    still has remaining best-of-N games. Those series keep the wave open.
    """
    me_state = _me_state(config)
    slot_winners = me_state.get("slot_winners", {})
    slot_teams = me_state.get("slot_teams", {})
    series_wins = config.get("series_wins", {})
    for slot_key in wave_slots:
        slot = blueprint.slots.get(slot_key)
        if _live_two_team_slot(slot_teams, slot_key):
            if slot is None:
                return False
            series_length = _slot_series_length(config, slot)
            wins = series_wins.get(slot_key, {})
            if slot_key in slot_winners and (not wins or _series_decided(wins, series_length)):
                continue
            if not _series_decided(wins, series_length):
                return False
            if slot_key not in slot_winners:
                return False
            continue
        if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=slot_teams):
            continue
        if _compact_full_split_unused_slot(me_state, slot_key):
            continue
        if is_full_split_vacated_drop_slot(slot_key, blueprint, config):
            continue
        if _full_split_empty_winners_opener(slot_key, blueprint, config):
            continue
        if is_full_split_vacated_winners_slot(slot_key, blueprint, config):
            continue
        if is_skippable_grand_final_slot(slot_key, blueprint, config):
            continue
        if slot_key in slot_winners:
            continue
        if slot is None:
            continue
        teams = slot_teams.get(slot_key)
        if not teams or teams[0] is None or teams[1] is None:
            return False
        series_length = _slot_series_length(config, slot)
        wins = series_wins.get(slot_key, {})
        if not _series_decided(wins, series_length):
            return False
        if slot_key not in slot_winners:
            return False
    return True


def rewind_multi_elim_wave_for_incomplete_slots(
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """Rewind current_wave_index when a prior wave still has undecided matches.

    Play-in losers brackets can incorrectly advance past skipped L-R1/L-R2
    slots; this puts simulation back on the earliest incomplete wave.
    """
    state = _me_state(config)
    current = int(state.get("current_wave_index", 0))
    if current <= 0:
        return False

    waves = config.get("me_waves") or blueprint.waves
    slot_winners = state.get("slot_winners", {})
    slot_teams = state.get("slot_teams", {})

    series_wins = config.get("series_wins") or {}
    for wave_idx in range(min(current, len(waves))):
        for slot_key in waves[wave_idx]:
            slot = blueprint.slots.get(slot_key)
            if _live_two_team_slot(slot_teams, slot_key):
                series_length = _slot_series_length(config, slot) if slot is not None else 1
                wins = series_wins.get(slot_key) or {}
                series_done = bool(wins) and _series_decided(wins, series_length)
                if slot_key in slot_winners and (not wins or series_done):
                    continue
                if not series_done and wave_idx < current:
                    state["current_wave_index"] = wave_idx
                    _save_stage_config(stage, config)
                    return True
                continue
            if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=slot_teams):
                continue
            if _compact_full_split_unused_slot(state, slot_key):
                continue
            if is_full_split_vacated_drop_slot(slot_key, blueprint, config):
                continue
            if _full_split_empty_winners_opener(slot_key, blueprint, config):
                continue
            if is_full_split_vacated_winners_slot(slot_key, blueprint, config):
                continue
            if is_unused_triple_elim_gf_slot(slot_key, blueprint, config):
                continue
            if slot_key in slot_winners:
                continue
            if slot is None:
                continue
            teams = slot_teams.get(slot_key)
            if not teams or teams[0] is None or teams[1] is None:
                if teams and (teams[0] is not None or teams[1] is not None):
                    continue
            if wave_idx < current:
                state["current_wave_index"] = wave_idx
                _save_stage_config(stage, config)
                return True
    return False


def _winners_bracket_final_key(blueprint: BracketBlueprint, prefix: str = "") -> str:
    """Slot key for the winners-bracket championship series."""
    max_round = 0
    for key, slot in blueprint.slots.items():
        if not key.startswith(f"{prefix}W-R"):
            continue
        if slot.tree != "W":
            continue
        max_round = max(max_round, slot.round)
    if max_round <= 0:
        max_round = _max_winners_round(blueprint)
    return f"{prefix}W-R{max_round}-M1"


def _losers_bracket_final_key(
    blueprint: BracketBlueprint,
    tree: str,
    prefix: str = "",
) -> str | None:
    """Slot key for the last series in a losers tree, or None if empty."""
    max_round = 0
    for key, slot in blueprint.slots.items():
        if prefix and not key.startswith(prefix):
            continue
        if slot.tree != tree:
            continue
        max_round = max(max_round, int(slot.round))
    if max_round <= 0:
        max_round = _max_losers_round(blueprint, tree)
    if max_round <= 0:
        return None
    return f"{prefix}{tree}-R{max_round}-M1"


def _independent_prefix_for_slot(slot_key: str) -> str:
    """Return ``B{n}-`` prefix when slot is in an independent mini-bracket."""
    return independent_prefix_for_slot(slot_key)


def _next_gf_slot_key(state: dict[str, Any], prefix: str = "") -> str:
    """Allocate the next unused GF-Mn slot key for a triple-elim finals series."""
    used = 0
    marker = f"{prefix}GF-M"
    for key in state.get("slot_winners", {}):
        if key.startswith(marker):
            used = max(used, int(key.rsplit("-M", 1)[1]))
    for key, teams in (state.get("slot_teams") or {}).items():
        if key.startswith(marker) and teams and (teams[0] is not None or teams[1] is not None):
            used = max(used, int(key.rsplit("-M", 1)[1]))
    return f"{prefix}GF-M{used + 1}"


def _triple_finals_bucket(state: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Per-bracket finals state; migrates legacy single-bracket top-level keys."""
    by_prefix = state.setdefault("triple_finals_by_prefix", {})
    if prefix == "" and "" not in by_prefix and state.get("triple_finals_phase"):
        by_prefix[""] = {
            "phase": state.get("triple_finals_phase"),
            "w": state.get("triple_finals_w"),
            "m": state.get("triple_finals_m"),
            "l": state.get("triple_finals_l"),
            "challenger": state.get("triple_finals_challenger"),
            "next_slot": state.get("triple_finals_next_slot"),
            "advance_wave": state.get("triple_finals_advance_wave"),
        }
    return by_prefix.setdefault(prefix, {})


def _mirror_legacy_triple_finals_keys(state: dict[str, Any]) -> None:
    """Keep top-level triple_finals_* in sync for classic single-bracket repair."""
    bucket = (state.get("triple_finals_by_prefix") or {}).get("")
    if not bucket:
        return
    state["triple_finals_phase"] = bucket.get("phase")
    state["triple_finals_w"] = bucket.get("w")
    state["triple_finals_m"] = bucket.get("m")
    state["triple_finals_l"] = bucket.get("l")
    state["triple_finals_challenger"] = bucket.get("challenger")
    state["triple_finals_next_slot"] = bucket.get("next_slot")
    state["triple_finals_advance_wave"] = bucket.get("advance_wave")


def _ensure_gf_slot_in_blueprint(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    slot_key: str,
) -> BracketSlotDef:
    """Ensure a runtime GF slot exists on the blueprint and in stage config."""
    existing = blueprint.slots.get(slot_key)
    if existing is not None:
        return existing
    match_index = int(slot_key.rsplit("-M", 1)[1])
    slot = BracketSlotDef(
        key=slot_key,
        tree="GF",
        round=match_index,
        match=match_index,
        wave=0,
        source_a=ParticipantSource("none"),
        source_b=ParticipantSource("none"),
    )
    blueprint.slots[slot_key] = slot
    me_slots = config.setdefault("me_slots", {})
    me_slots[slot_key] = {
        "tree": "GF",
        "round": match_index,
        "match": match_index,
        "wave": 0,
        "source_a": {"kind": "none", "slot": None, "seed": None},
        "source_b": {"kind": "none", "slot": None, "seed": None},
        "loser_to": None,
    }
    gf_list = list(config.get("me_grand_final_slots") or [])
    if slot_key not in gf_list:
        gf_list.append(slot_key)
        config["me_grand_final_slots"] = gf_list
    return slot


def _gf_team_loss_count(loss_counts: dict[str, Any], team_id: int) -> int:
    """Series losses for a team from ``loss_counts`` (string keys)."""
    return int(loss_counts.get(str(team_id), 0))


def _gf_teams_by_most_losses(team_ids: list[int], loss_counts: dict[str, Any]) -> list[int]:
    """Sort team ids by losses descending, then id ascending for stable ties."""
    return sorted(
        (int(team_id) for team_id in team_ids),
        key=lambda team_id: (-_gf_team_loss_count(loss_counts, team_id), team_id),
    )


def pick_grand_finals_pairing(
    alive_team_ids: list[int],
    loss_counts: dict[str, Any],
    *,
    prior_winner_id: int | None = None,
    prior_loser_id: int | None = None,
) -> tuple[int, int] | None:
    """Choose the next GF pair for 2+ alive finalists (SIM-351).

    Rules:
      - 2 alive → they play each other
      - First game / no prior / prior loser eliminated with 3+ still alive →
        two teams with most losses
      - Otherwise → loser of prior + alive team with most losses that is not
        the prior winner (and not the loser)
    """
    alive = [int(team_id) for team_id in alive_team_ids]
    if len(alive) < 2:
        return None
    if len(alive) == 2:
        ordered = _gf_teams_by_most_losses(alive, loss_counts)
        return ordered[0], ordered[1]

    if prior_winner_id is None or prior_loser_id is None or int(prior_loser_id) not in alive:
        ordered = _gf_teams_by_most_losses(alive, loss_counts)
        return ordered[0], ordered[1]

    winner_id = int(prior_winner_id)
    loser_id = int(prior_loser_id)
    candidates = [team_id for team_id in alive if team_id not in {winner_id, loser_id}]
    if not candidates:
        ordered = _gf_teams_by_most_losses(alive, loss_counts)
        return ordered[0], ordered[1]
    partner_id = _gf_teams_by_most_losses(candidates, loss_counts)[0]
    return loser_id, partner_id


def _gf_alive_finalists(
    bucket: dict[str, Any],
    loss_counts: dict[str, Any],
    loss_limit: int,
) -> list[int]:
    """Finalists still under the elimination loss limit."""
    raw = bucket.get("finalists")
    if not raw:
        raw = [bucket.get("w"), bucket.get("m"), bucket.get("l")]
    alive: list[int] = []
    for team_id in raw:
        if team_id is None:
            continue
        tid = int(team_id)
        if _gf_team_loss_count(loss_counts, tid) < loss_limit:
            alive.append(tid)
    return alive


def _snapshot_gf_pair_losses(
    state: dict[str, Any],
    config: dict[str, Any],
    slot_key: str,
    team_a_id: int,
    team_b_id: int,
) -> None:
    """Freeze each side's loss count at pairing time for GF UI labels."""
    loss_counts = config.get("loss_counts") or {}
    state.setdefault("gf_pair_losses", {})[slot_key] = {
        str(int(team_a_id)): _gf_team_loss_count(loss_counts, int(team_a_id)),
        str(int(team_b_id)): _gf_team_loss_count(loss_counts, int(team_b_id)),
    }


def _queue_triple_finals_series(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    team_a_id: int,
    team_b_id: int,
    slot_key: str | None = None,
    prefix: str = "",
) -> str:
    """Place the next triple-elim finals series into a GF slot and ensure its wave exists."""
    slot_key = slot_key or _next_gf_slot_key(state, prefix)
    _ensure_gf_slot_in_blueprint(blueprint, config, slot_key)
    state.setdefault("slot_teams", {})[slot_key] = [team_a_id, team_b_id]
    state.setdefault("slot_winners", {}).pop(slot_key, None)
    config.setdefault("series_wins", {}).pop(slot_key, None)
    _snapshot_gf_pair_losses(state, config, slot_key, team_a_id, team_b_id)

    waves = list(config.get("me_waves") or blueprint.waves)
    # Drop empty trailing waves that only reference future GF slots we are replacing.
    if not any(slot_key in wave for wave in waves):
        waves.append([slot_key])
        config["me_waves"] = waves
        blueprint.waves = waves
    bucket = _triple_finals_bucket(state, prefix)
    bucket["next_slot"] = slot_key
    _mirror_legacy_triple_finals_keys(state)
    return slot_key


def _prepare_triple_elim_finals_for_prefix(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    prefix: str = "",
) -> None:
    """When W/M/L champs are known, start GF with the two highest-loss finalists."""
    bucket = _triple_finals_bucket(state, prefix)
    if bucket.get("phase"):
        return

    w_key = _winners_bracket_final_key(blueprint, prefix)
    m_key = _losers_bracket_final_key(blueprint, "L1", prefix)
    l_key = _losers_bracket_final_key(blueprint, "L2", prefix)
    if not m_key or not l_key:
        return
    slot_winners = state.get("slot_winners") or {}
    w_id = slot_winners.get(w_key)
    m_id = slot_winners.get(m_key)
    l_id = slot_winners.get(l_key)
    if w_id is None or m_id is None or l_id is None:
        return

    w_id, m_id, l_id = int(w_id), int(m_id), int(l_id)
    bucket["w"] = w_id
    bucket["m"] = m_id
    bucket["l"] = l_id
    bucket["finalists"] = [w_id, m_id, l_id]
    bucket["phase"] = "finals"
    loss_counts = config.get("loss_counts") or {}
    pair = pick_grand_finals_pairing([w_id, m_id, l_id], loss_counts)
    if pair is None:
        return
    _queue_triple_finals_series(
        blueprint,
        config,
        state,
        team_a_id=pair[0],
        team_b_id=pair[1],
        slot_key=f"{prefix}GF-M1",
        prefix=prefix,
    )
    _mirror_legacy_triple_finals_keys(state)


def _prepare_triple_elim_finals(
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
) -> None:
    """When W/M/L champs are known, start loss-based GF pairing (per independent bracket)."""
    if config.get("me_format") == "double_elim":
        return
    if blueprint.format != "triple_elim":
        return
    for prefix in _independent_bracket_prefixes(config):
        _prepare_triple_elim_finals_for_prefix(blueprint, config, state, prefix)


def _advance_triple_elim_finals_after_series(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    state: dict[str, Any],
    *,
    completed_slot_key: str,
    winner_id: int,
    loser_id: int | None,
) -> None:
    """Drive loss-based GF pairing until one finalist remains (hits loss limit)."""
    if loser_id is None:
        return
    prefix = _independent_prefix_for_slot(completed_slot_key)
    bucket = _triple_finals_bucket(state, prefix)
    loss_limit = _elimination_loss_limit(stage.format) or 3
    loss_counts = config.setdefault("loss_counts", {})
    # Legacy phases (ml_opener / ml_rematch / challenger_vs_w) continue under "finals".
    if bucket.get("phase") in {None, "ml_opener", "ml_rematch", "challenger_vs_w"}:
        bucket["phase"] = "finals"
    if bucket.get("phase") == "complete":
        return

    w_id = bucket.get("w")
    if w_id is None:
        w_id = state.get("slot_winners", {}).get(_winners_bracket_final_key(blueprint, prefix))
        bucket["w"] = w_id
    if not bucket.get("finalists"):
        bucket["finalists"] = [
            int(team_id)
            for team_id in (bucket.get("w"), bucket.get("m"), bucket.get("l"))
            if team_id is not None
        ]

    winner_id = int(winner_id)
    loser_id = int(loser_id)
    alive = _gf_alive_finalists(bucket, loss_counts, loss_limit)

    if len(alive) <= 1:
        champion_id = alive[0] if alive else winner_id
        _record_bracket_champion(state, int(champion_id))
        bucket["phase"] = "complete"
        bucket["challenger"] = winner_id
        expected = _expected_champion_count(config)
        if len(_champion_team_ids(state)) >= expected:
            if expected == 1:
                state["champion_team_id"] = int(champion_id)
            stage.status = "complete"
        _mirror_legacy_triple_finals_keys(state)
        return

    pair = pick_grand_finals_pairing(
        alive,
        loss_counts,
        prior_winner_id=winner_id,
        prior_loser_id=loser_id,
    )
    if pair is None:
        _mirror_legacy_triple_finals_keys(state)
        return

    bucket["phase"] = "finals"
    bucket["challenger"] = winner_id
    _queue_triple_finals_series(
        blueprint,
        config,
        state,
        team_a_id=pair[0],
        team_b_id=pair[1],
        prefix=prefix,
    )
    bucket["advance_wave"] = True
    _mirror_legacy_triple_finals_keys(state)

def _prepare_grand_final_reset(config: dict[str, Any], blueprint: BracketBlueprint) -> None:
    """Set up GF-M2 teams when a bracket-reset grand final is needed.

    After GF-M1, if the losers-bracket team won, the winners-bracket champion
    gets a second chance in GF-M2. This fills that match's two teams.
    """
    state = _me_state(config)
    if blueprint.format == "triple_elim":
        _prepare_triple_elim_finals(blueprint, config, state)
        return
    if advance_wb_and_lb_enabled(config):
        return

    reset_by_prefix = state.setdefault("grand_final_reset_needed_by_prefix", {})
    # Legacy single-bracket flag maps onto the empty prefix.
    if state.get("grand_final_reset_needed") and "" not in reset_by_prefix:
        reset_by_prefix[""] = True

    for prefix in _independent_bracket_prefixes(config):
        if not reset_by_prefix.get(prefix):
            continue
        prepared_key = f"grand_final_reset_prepared{prefix and ('_' + prefix.rstrip('-'))}"
        # Prefer a dict of prepared flags keyed by prefix.
        prepared_by_prefix = state.setdefault("grand_final_reset_prepared_by_prefix", {})
        if prepared_by_prefix.get(prefix) or (prefix == "" and state.get("grand_final_reset_prepared")):
            continue
        gf1_key = f"{prefix}GF-M1"
        gf2_key = f"{prefix}GF-M2"
        gf1_winner = state.get("slot_winners", {}).get(gf1_key)
        gf1_teams = state.get("slot_teams", {}).get(gf1_key)
        if gf1_winner is None or not gf1_teams:
            continue
        losers_side = gf1_teams[1] if gf1_teams[0] == gf1_winner else gf1_teams[0]
        state.setdefault("slot_teams", {})[gf2_key] = [gf1_winner, losers_side]
        prepared_by_prefix[prefix] = True
        if prefix == "":
            state["grand_final_reset_prepared"] = True


def _slot_keys_with_games(db: Session, stage: TournamentStage) -> set[str]:
    """Return bracket slot keys that already have persisted games for this stage."""
    rows = db.scalars(
        select(TournamentGame.bracket_slot).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot.isnot(None))
        )
    ).all()
    return set(rows)


def _rebuild_fixed_tree_unplayed_rounds(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """When reseed is off, clear stale 1vN pairings and restore fixed-tree lanes.

    Played rounds stay authoritative. Unplayed winners/losers rounds that were
    previously 1vN-paired (or marked reseeded) are cleared so participants
    resolve from feeder winners/losers again. Play-in W-R2 is re-applied with
    fixed bye[i] vs play-in[i] pairings when needed.
    """
    _sync_slot_state_from_games(db, stage, blueprint, config)
    state = _me_state(config)
    played_slots = _slot_keys_with_games(db, stage)
    slot_teams = state.setdefault("slot_teams", {})
    slot_winners = state.setdefault("slot_winners", {})
    series_wins = config.setdefault("series_wins", {})

    def _clear_unplayed_slots(round_slots: list[str]) -> None:
        for slot_key in round_slots:
            if slot_key in played_slots or slot_key in slot_winners:
                continue
            slot_teams.pop(slot_key, None)
            series_wins.pop(slot_key, None)

    winners_reseeded = set(state.get("winners_reseeded_rounds") or [])
    for round_number in range(2, _max_winners_round(blueprint) + 1):
        round_slots = _sorted_winners_round_slots(blueprint, round_number)
        if any(slot_key in played_slots for slot_key in round_slots):
            continue
        if _compact_round_key("W", round_number) in _compact_paired_rounds(state):
            continue
        winners_reseeded.discard(round_number)
        _clear_unplayed_slots(round_slots)
    state["winners_reseeded_rounds"] = sorted(winners_reseeded)

    losers_reseeded = set(state.get("losers_reseeded_rounds") or [])
    split_entry_seeded = bool(state.get("split_entry_losers_seeded"))
    for tree in _loser_trees(blueprint):
        for lr_round in range(1, _max_losers_round(blueprint, tree) + 1):
            lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
            if any(slot_key in played_slots for slot_key in lr_slots):
                continue
            # Keep split-entry opening seats (middle→L1 / losers→L2 / DE→L).
            if split_entry_seeded and lr_round == 1 and not (
                tree == "L1" and state.get("full_split_l1_r1_paired")
            ):
                continue
            if tree == "L1" and lr_round == 1 and state.get("full_split_l1_r1_paired"):
                continue
            if tree == "L1" and lr_round == 2 and state.get("full_split_l1_r2_paired"):
                continue
            if tree == "L2" and lr_round == 2 and state.get("full_split_l2_r2_paired"):
                continue
            if tree == "L2" and lr_round == 3 and state.get("full_split_l2_r3_paired"):
                continue
            if _compact_round_key(tree, lr_round) in _compact_paired_rounds(state):
                continue
            losers_reseeded.discard(_losers_round_reseed_key(tree, lr_round))
            _clear_unplayed_slots(lr_slots)
    state["losers_reseeded_rounds"] = sorted(losers_reseeded)

    play_in_byes = play_in_byes_count(config)
    if play_in_byes > 0:
        wr2_slots = _sorted_wr2_slots(blueprint)
        if not any(slot_key in played_slots for slot_key in wr2_slots):
            state.pop("play_in_reseed_applied", None)
            _clear_unplayed_slots(wr2_slots)

    for slot_key, slot in blueprint.slots.items():
        if slot_key in played_slots or slot_key in slot_winners:
            continue
        if _compact_full_split_unused_slot(state, slot_key):
            continue
        if slot.tree == "W" and slot.round == 1:
            continue
        if slot.tree == "GF":
            continue
        _resolve_slot_participants(
            slot,
            state=state,
            slot_winners=slot_winners,
            reseed_each_round=False,
            play_in_byes=play_in_byes,
        )

    _maybe_apply_play_in_reseed(db, stage, blueprint, config)
    _maybe_pair_full_split_winners_r2(db, stage, blueprint, config)
    _maybe_pair_full_split_continuation(db, stage, blueprint, config)
    rewind_multi_elim_wave_for_incomplete_slots(stage, blueprint, config)
    _save_stage_config(stage, config)


def refresh_reseed_slot_teams(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> None:
    """Rebuild reseed pairing state from played games without discarding results.

    Called when reseed settings change or bracket state needs rebuilding. Rounds
    that already have games are treated as authoritative history and are marked
    reseeded so they are never re-paired; only rounds without games are cleared
    and re-paired 1vN (stale fixed-tree results with no games behind them are
    replaced by _maybe_apply_losers_round_reseed's stale-round detection).

    When reseed_each_round is False, skips winner/loser reseed helpers and
    rebuilds fixed-tree pairings for unplayed rounds that were left 1vN.
    """
    seeding = parse_bracket_seeding_config(config)
    if not _effective_reseed_each_round(config):
        _rebuild_fixed_tree_unplayed_rounds(db, stage, blueprint, config)
        return

    _sync_slot_state_from_games(db, stage, blueprint, config)
    state = _me_state(config)
    played_slots = _slot_keys_with_games(db, stage)
    slot_teams = state.setdefault("slot_teams", {})
    slot_winners = state.setdefault("slot_winners", {})

    def _round_state_intact(round_slots: list[str]) -> bool:
        """Every slot is vacated, has a recorded winner, or has both teams paired."""
        for slot_key in round_slots:
            if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=slot_teams):
                continue
            if slot_key in slot_winners:
                continue
            teams = slot_teams.get(slot_key)
            if not teams or teams[0] is None or teams[1] is None:
                return False
        return True

    # Plain: A round with games in the books is authoritative history — keep its
    # pairings and results and mark it reseeded so it is never re-paired. A round
    # with games but broken pairing state is wiped so reseed can rebuild it.
    winners_reseeded = set(state.get("winners_reseeded_rounds") or [])
    for round_number in range(2, _max_winners_round(blueprint) + 1):
        round_slots = _sorted_winners_round_slots(blueprint, round_number)
        if not any(slot_key in played_slots for slot_key in round_slots):
            # A round marked reseeded but with no games and broken pairings was
            # damaged (e.g. by a repair wiping slot_teams); unmark it so the
            # winners reseed below can re-pair it from the prior round.
            if round_number in winners_reseeded and not _round_state_intact(round_slots):
                winners_reseeded.discard(round_number)
            continue
        if _round_state_intact(round_slots):
            winners_reseeded.add(round_number)
            continue
        for later_round in range(round_number, _max_winners_round(blueprint) + 1):
            later_slots = _sorted_winners_round_slots(blueprint, later_round)
            _clear_losers_reseed_slot_state(state, config, later_slots)
            _delete_bracket_slot_games(db, stage, later_slots)
            winners_reseeded.discard(later_round)
        break
    state["winners_reseeded_rounds"] = sorted(winners_reseeded)

    losers_reseeded = set(state.get("losers_reseeded_rounds") or [])
    for tree in _loser_trees(blueprint):
        for lr_round in range(1, _max_losers_round(blueprint, tree) + 1):
            lr_slots = _sorted_tree_round_slots(blueprint, tree, lr_round)
            if not any(slot_key in played_slots for slot_key in lr_slots):
                continue
            if _round_state_intact(lr_slots):
                losers_reseeded.add(_losers_round_reseed_key(tree, lr_round))
                continue
            state["losers_reseeded_rounds"] = sorted(losers_reseeded)
            _clear_stale_losers_round_results(
                db, stage, blueprint, config, state, tree=tree, from_round=lr_round
            )
            losers_reseeded = set(state.get("losers_reseeded_rounds") or [])
            break
    state["losers_reseeded_rounds"] = sorted(losers_reseeded)

    _maybe_apply_play_in_reseed(db, stage, blueprint, config)
    _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
    _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
    rewind_multi_elim_wave_for_incomplete_slots(stage, blueprint, config)
    _save_stage_config(stage, config)


# -----------------------------------------------------------------------------
# Public Entry Points — Initialize and Simulate
# -----------------------------------------------------------------------------


def initialize_multi_elim_stage(db: Session, stage: TournamentStage) -> None:
    """Set up bracket config, seed teams, and reset the stage to wave 1."""
    blueprint = ensure_multi_elim_config(db, stage)
    seed_multi_elim_entries(db, stage, blueprint)
    config = stage.config or {}
    blueprint = load_blueprint_from_config(config) if config.get("me_slots") else blueprint
    _maybe_pair_full_split_continuation(db, stage, blueprint, config)
    stage.current_bracket_round = 1
    db.flush()


def simulate_multi_elim_wave(db: Session, stage: TournamentStage, *, write_logs: bool = True) -> dict[str, Any]:
    """Simulate one wave of multi-elimination bracket play.

    Schedules games for the current wave, simulates them, applies reseeds,
    advances the wave index when complete, and returns a status summary dict.
    """
    config = stage.config or {}
    blueprint = ensure_multi_elim_config(db, stage)
    config = stage.config or {}
    if _force_fixed_tree_for_independent_brackets(stage, config):
        config = stage.config or {}
    seed_multi_elim_entries(db, stage, blueprint)
    repair_unseated_split_losers(db, stage)
    config = stage.config or {}
    blueprint = load_blueprint_from_config(config) if config.get("me_slots") else blueprint
    state = _me_state(config)

    # Rebuild slot_teams / route drop-bracket losers from played games when
    # state was wiped or never recorded (common stuck cause with independent
    # brackets and reseed_each_round=False).
    _repair_unrouted_series_losers(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)

    repair_play_in_wr2_if_unreseeded(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)

    if stage.format == "triple_elim" and repair_triple_elim_finals_if_needed(db, stage, blueprint, config):
        config = stage.config or {}
        blueprint = load_blueprint_from_config(config)
        state = _me_state(config)

    if stage.format == "triple_elim" and repair_triple_elim_waves_if_needed(stage, config):
        config = stage.config or {}
        blueprint = load_blueprint_from_config(config)
        state = _me_state(config)

    _prepare_grand_final_reset(config, blueprint)
    rewind_multi_elim_wave_for_incomplete_slots(stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)

    wave_slots = _current_wave_slots(blueprint, config)
    seed_map = _entry_seed_map(db, stage)
    seeding = parse_bracket_seeding_config(config)
    play_in_byes = play_in_byes_count(config)
    reseed_each_round = _effective_reseed_each_round(config)
    _maybe_pair_full_split_winners_r2(db, stage, blueprint, config)
    _maybe_pair_full_split_continuation(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)
    _process_bye_slots(db, stage, blueprint, config, wave_slots=wave_slots, seed_map=seed_map)
    _process_play_in_loser_byes(db, stage, blueprint, config, wave_slots=wave_slots)
    _process_completed_slots(db, stage, blueprint, config)
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_play_in_reseed(db, stage, blueprint, config)
    )
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
    )
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
    )
    state = _me_state(config)
    if not reseed_each_round:
        _rebuild_fixed_tree_unplayed_rounds(db, stage, blueprint, config)
        config = stage.config or {}
        state = _me_state(config)
    _maybe_pair_full_split_winners_r2(db, stage, blueprint, config)
    _maybe_pair_full_split_continuation(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)
    _process_bye_slots(
        db,
        stage,
        blueprint,
        config,
        wave_slots=list(blueprint.slots),
        seed_map=seed_map,
    )
    _process_completed_slots(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)
    if not wave_slots and len(_champion_team_ids(state)) >= _expected_champion_count(config):
        stage.status = "complete"
        db.flush()
        return {"stage_id": stage.id, "format": stage.format, "round": state.get("current_wave_index", 0), "games": 0, "status": "complete", "round_complete": True}

    if not wave_slots:
        state["current_wave_index"] = len(config.get("me_waves") or blueprint.waves)
        db.flush()
        return {"stage_id": stage.id, "format": stage.format, "round": state["current_wave_index"], "games": 0, "status": stage.status, "round_complete": True}

    slot_winners = state.setdefault("slot_winners", {})
    scheduled: list[TournamentGame] = []
    wave_number = int(state.get("current_wave_index", 0)) + 1
    stage.current_bracket_round = wave_number

    for slot_key in wave_slots:
        slot = blueprint.slots[slot_key]
        if _compact_full_split_unused_slot(state, slot_key):
            continue
        team_a, team_b = _resolve_slot_participants(
            slot,
            state=state,
            slot_winners=slot_winners,
            reseed_each_round=reseed_each_round,
            play_in_byes=play_in_byes,
        )
        if team_a is None or team_b is None:
            continue
        series_length = _slot_series_length(config, slot)
        scheduled.extend(
            _schedule_slot_games(
                db,
                stage,
                slot_key=slot_key,
                team_a_id=team_a,
                team_b_id=team_b,
                wave_number=wave_number,
                series_length=series_length,
                config=config,
            )
        )

    game_ids = [row.game_id for row in scheduled]
    games_by_id = {
        game.id: game
        for game in db.scalars(select(Game).where(Game.id.in_(game_ids))).all()
    } if game_ids else {}
    pending = [row for row in scheduled if games_by_id.get(row.game_id) and games_by_id[row.game_id].status != "final"]
    from backend.sim.engine import build_sim_cache_for_games, simulate_games_batch

    pending_games = [games_by_id[row.game_id] for row in pending if row.game_id in games_by_id]
    day_cache = build_sim_cache_for_games(db, pending_games)
    if pending_games:
        simulate_games_batch(db, pending_games, write_logs=write_logs, flush=False, cache=day_cache)
    for tournament_game in pending:
        game = games_by_id.get(tournament_game.game_id) or db.get(Game, tournament_game.game_id)
        if game is None:
            continue
        wins = config.setdefault("series_wins", {}).setdefault(tournament_game.bracket_slot, {})
        winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        wins[str(winner_id)] = wins.get(str(winner_id), 0) + 1
    if pending:
        db.flush()

    _save_stage_config(stage, config)
    # After save, config and stage.config diverge — keep working on stage.config.
    config = stage.config or {}
    _process_completed_slots(db, stage, blueprint, config)
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_play_in_reseed(db, stage, blueprint, config)
    )
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
    )
    _apply_and_sync_config(
        stage, config, lambda: _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
    )
    config = stage.config or {}
    _maybe_pair_full_split_winners_r2(db, stage, blueprint, config)
    _maybe_pair_full_split_continuation(db, stage, blueprint, config)
    config = stage.config or {}
    state = _me_state(config)

    remaining_pending = []
    for slot_key in wave_slots:
        slot = blueprint.slots.get(slot_key)
        if slot is None:
            continue
        if _compact_full_split_unused_slot(state, slot_key):
            continue
        series_length = _slot_series_length(config, slot)
        wins = config.get("series_wins", {}).get(slot_key, {})
        if not _series_decided(wins, series_length):
            tournament_games = db.scalars(
                select(TournamentGame).where(
                    and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot == slot_key)
                )
            ).all()
            remaining_pending.extend(tournament_games)

    if remaining_pending:
        db.flush()
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": wave_number,
            "games": len(pending),
            "status": stage.status,
            "round_complete": False,
        }

    # Plain: When every match in this wave is finished, decide champion or advance.
    if _wave_complete(blueprint, config, wave_slots):
        if stage.format == "triple_elim":
            prefixes = _independent_bracket_prefixes(config)
            expected_champions = _expected_champion_count(config)
            advance_wave = bool(state.pop("triple_finals_advance_wave", False))
            for prefix in prefixes:
                if _triple_finals_bucket(state, prefix).pop("advance_wave", False):
                    advance_wave = True

            if len(_champion_team_ids(state)) >= expected_champions:
                if expected_champions == 1 and _champion_team_ids(state):
                    state["champion_team_id"] = _champion_team_ids(state)[0]
                stage.status = "complete"
            elif advance_wave:
                state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
            else:
                # Pre-finals waves: advance; finals preparation may fill GF-M1 next call.
                _prepare_triple_elim_finals(blueprint, config, state)
                waves = config.get("me_waves") or blueprint.waves
                jumped = False
                for prefix in prefixes:
                    gf1 = f"{prefix}GF-M1"
                    bucket = _triple_finals_bucket(state, prefix)
                    if bucket.get("phase") and gf1 not in (state.get("slot_winners") or {}):
                        for index, wave in enumerate(waves):
                            if gf1 in wave:
                                state["current_wave_index"] = index
                                jumped = True
                                break
                        if jumped:
                            break
                if not jumped:
                    state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
            _mirror_legacy_triple_finals_keys(state)
        elif stage.format == "double_elim":
            reset_by_prefix = state.setdefault("grand_final_reset_needed_by_prefix", {})
            if state.get("grand_final_reset_needed") and "" not in reset_by_prefix:
                reset_by_prefix[""] = True
            prefixes = _independent_bracket_prefixes(config)
            expected_champions = _expected_champion_count(config)
            advanced_wave = False
            if advance_wb_and_lb_enabled(config):
                # No grand finals: WB final winner + LB final winner both advance.
                for prefix in prefixes:
                    wr_key = _winners_bracket_final_key(blueprint, prefix)
                    lr_key = _losers_bracket_final_key(blueprint, "L", prefix)
                    wr_winner = state.get("slot_winners", {}).get(wr_key)
                    lr_winner = state.get("slot_winners", {}).get(lr_key) if lr_key else None
                    if wr_winner is not None and lr_winner is not None:
                        _record_bracket_champion(state, int(wr_winner))
                        _record_bracket_champion(state, int(lr_winner))
                        continue
                    if wr_winner is not None or lr_winner is not None:
                        advanced_wave = True
            else:
                for prefix in prefixes:
                    gf1_key = f"{prefix}GF-M1"
                    gf2_key = f"{prefix}GF-M2"
                    gf_winner = state.get("slot_winners", {}).get(gf1_key)
                    gf_reset_winner = state.get("slot_winners", {}).get(gf2_key)
                    wr_champion_id = state.get("slot_winners", {}).get(
                        _winners_bracket_final_key(blueprint, prefix)
                    )
                    if gf_reset_winner is not None:
                        _record_bracket_champion(state, int(gf_reset_winner))
                        reset_by_prefix[prefix] = False
                        continue
                    if gf_winner is not None and not reset_by_prefix.get(prefix):
                        # Standard DE: if the losers-bracket champ wins GF-M1, the
                        # winners-bracket champ gets a GF-M2 reset (must lose twice).
                        # Unused GF-M2 slots on other independent brackets are skipped
                        # via is_unused_grand_final_reset_slot so waves do not stall.
                        if wr_champion_id is not None and gf_winner != wr_champion_id:
                            reset_by_prefix[prefix] = True
                            if prefix == "":
                                state["grand_final_reset_needed"] = True
                            advanced_wave = True
                        else:
                            _record_bracket_champion(state, int(gf_winner))
                        continue
                    if (
                        gf_winner is not None
                        and reset_by_prefix.get(prefix)
                        and gf1_key in wave_slots
                        and gf2_key not in (state.get("slot_winners") or {})
                    ):
                        advanced_wave = True
            champions = _champion_team_ids(state)
            if len(champions) >= expected_champions:
                if expected_champions == 1 and champions:
                    state["champion_team_id"] = champions[0]
                stage.status = "complete"
            elif advanced_wave or len(champions) < expected_champions:
                state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
        elif stage.format == "single_elim":
            # Independent SE: one champion per mini-bracket when W final is decided.
            prefixes = _independent_bracket_prefixes(config)
            expected_champions = _expected_champion_count(config)
            for prefix in prefixes:
                wr_winner = state.get("slot_winners", {}).get(
                    _winners_bracket_final_key(blueprint, prefix)
                )
                if wr_winner is not None:
                    _record_bracket_champion(state, int(wr_winner))
            champions = _champion_team_ids(state)
            if len(champions) >= expected_champions:
                if expected_champions == 1 and champions:
                    state["champion_team_id"] = champions[0]
                stage.status = "complete"
            else:
                state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
        else:
            state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
    elif not scheduled and wave_slots:
        playable = []
        vacated = []
        blocked = []
        slot_teams_state = state.get("slot_teams", {})
        for slot_key in wave_slots:
            if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=slot_teams_state):
                vacated.append(slot_key)
                continue
            if _compact_full_split_unused_slot(state, slot_key):
                vacated.append(slot_key)
                continue
            if is_unused_grand_final_reset_slot(slot_key, blueprint, config):
                vacated.append(slot_key)
                continue
            if is_unused_triple_elim_gf_slot(slot_key, blueprint, config):
                vacated.append(slot_key)
                continue
            if slot_key in slot_winners:
                continue
            if _full_split_empty_winners_opener(slot_key, blueprint, config):
                continue
            if is_full_split_vacated_winners_slot(slot_key, blueprint, config):
                continue
            slot = blueprint.slots[slot_key]
            team_a, team_b = _resolve_slot_participants(
            slot,
            state=state,
            slot_winners=slot_winners,
            reseed_each_round=reseed_each_round,
            play_in_byes=play_in_byes,
        )
            if team_a is None or team_b is None:
                blocked.append(slot_key)
                continue
            series_length = _slot_series_length(config, slot)
            wins = config.get("series_wins", {}).get(slot_key, {})
            if _series_decided(wins, series_length):
                continue
            playable.append(slot_key)
        # Do not skip ahead when no matchups are ready — that creates empty bracket states.
        # Plain: Advance only when every non-vacated slot is decided; blocked slots must not be skipped.
        if not playable and wave_slots and not blocked:
            state["current_wave_index"] = int(state.get("current_wave_index", 0)) + 1
            _save_stage_config(stage, config)
            db.flush()
            return {
                "stage_id": stage.id,
                "format": stage.format,
                "round": wave_number,
                "games": 0,
                "status": stage.status,
                "round_complete": True,
            }
        if not playable and wave_slots:
            _save_stage_config(stage, config)
            db.flush()
            return {
                "stage_id": stage.id,
                "format": stage.format,
                "round": wave_number,
                "games": 0,
                "status": stage.status,
                "round_complete": False,
                "stuck": True,
            }

    _save_stage_config(stage, config)
    db.flush()
    return {
        "stage_id": stage.id,
        "format": stage.format,
        "round": wave_number,
        "games": len(pending),
        "status": stage.status,
        "round_complete": stage.status == "complete",
    }


# -----------------------------------------------------------------------------
# Maintenance and Status Sync
# -----------------------------------------------------------------------------


def repair_grand_final_reset_wave(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """Advance past GF-M1 when reset series is required but the wave index did not move.

    Fixes a stuck state where GF-M1 finished but the bracket did not advance to
    the GF-M2 wave. Supports single brackets and independent multi-brackets.
    """
    state = _me_state(config)
    reset_by_prefix = state.setdefault("grand_final_reset_needed_by_prefix", {})
    if state.get("grand_final_reset_needed") and "" not in reset_by_prefix:
        reset_by_prefix[""] = True
    if not any(bool(value) for value in reset_by_prefix.values()):
        return False

    needs_reset = False
    for prefix, needed in list(reset_by_prefix.items()):
        if not needed:
            continue
        if state.get("slot_winners", {}).get(f"{prefix}GF-M2") is not None:
            continue
        if f"{prefix}GF-M1" not in state.get("slot_winners", {}):
            continue
        needs_reset = True
        break
    if not needs_reset:
        return False

    waves = config.get("me_waves") or blueprint.waves
    wave_index = int(state.get("current_wave_index", 0))
    if wave_index >= len(waves):
        return False
    current_wave = list(waves[wave_index])
    if not current_wave or not all(slot_key.endswith("GF-M1") for slot_key in current_wave):
        return False

    _prepare_grand_final_reset(config, blueprint)
    state["current_wave_index"] = wave_index + 1
    _save_stage_config(stage, config)
    db.flush()
    return True


def repair_skipped_grand_final_resets(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """Queue GF-M2 when LB beat WB in GF1 but the bracket was wrongly crowned.

    Older independent-bracket logic crowned the GF-M1 winner immediately even when
    the losers-bracket champ beat the winners-bracket champ. Rewind those false
    champions on in-progress stages so the bracket-reset series can be played.
    Completed stages are left alone.
    """
    if stage.format != "double_elim" or stage.status == "complete":
        return False

    state = _me_state(config)
    reset_by_prefix = state.setdefault("grand_final_reset_needed_by_prefix", {})
    slot_winners = state.get("slot_winners") or {}
    changed = False
    for prefix in _independent_bracket_prefixes(config):
        gf1_key = f"{prefix}GF-M1"
        gf2_key = f"{prefix}GF-M2"
        gf1_winner = slot_winners.get(gf1_key)
        if gf1_winner is None or slot_winners.get(gf2_key) is not None:
            continue
        wr_champion_id = slot_winners.get(_winners_bracket_final_key(blueprint, prefix))
        if wr_champion_id is None or int(gf1_winner) == int(wr_champion_id):
            continue
        if reset_by_prefix.get(prefix):
            continue

        # Strip the false GF1 champion so the stage waits on GF-M2.
        champions = [team_id for team_id in _champion_team_ids(state) if int(team_id) != int(gf1_winner)]
        state["champion_team_ids"] = champions
        state["champion_team_id"] = champions[0] if len(champions) == 1 else None
        reset_by_prefix[prefix] = True
        if prefix == "":
            state["grand_final_reset_needed"] = True
        changed = True

        entry = db.scalar(
            select(TournamentEntry).where(
                and_(TournamentEntry.stage_id == stage.id, TournamentEntry.team_id == int(gf1_winner))
            )
        )
        if entry is not None and entry.status == "champion":
            entry.status = "active"

    if not changed:
        return False

    _prepare_grand_final_reset(config, blueprint)
    waves = config.get("me_waves") or blueprint.waves
    wave_index = int(state.get("current_wave_index", 0))
    if wave_index < len(waves) and all(slot.endswith("GF-M1") for slot in waves[wave_index]):
        state["current_wave_index"] = wave_index + 1
    else:
        for index, wave in enumerate(waves):
            if any(slot.endswith("GF-M2") for slot in wave):
                state["current_wave_index"] = index
                break
    if stage.status == "pending":
        stage.status = "in_progress"
    _save_stage_config(stage, config)
    db.flush()
    return True


def _gf_keys_for_prefix(state: dict[str, Any], prefix: str) -> list[str]:
    """Slot keys for this prefix's GF series (``GF-*`` or ``B{n}-GF-*``)."""
    marker = f"{prefix}GF-"
    keys = [
        key
        for key in list(state.get("slot_winners") or {}) + list(state.get("slot_teams") or {})
        if isinstance(key, str) and key.startswith(marker)
    ]
    return sorted(set(keys))


def _rewind_triple_elim_finals_for_prefix(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
    prefix: str,
    *,
    w_id: int,
    m_id: int,
    l_id: int,
) -> None:
    """Wipe one prefix's GF results and re-queue the M vs L opener."""
    state = _me_state(config)
    slot_winners = state.setdefault("slot_winners", {})
    slot_teams = state.setdefault("slot_teams", {})
    series_wins = config.setdefault("series_wins", {})
    marker = f"{prefix}GF-"

    gf_game_rows = db.scalars(
        select(TournamentGame).where(
            and_(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot.like(f"{marker}%"),
            )
        )
    ).all()
    purge_games(db, {row.game_id for row in gf_game_rows})

    prefix_gf_teams: set[int] = set()
    for key in list(slot_winners) + list(slot_teams):
        if not (isinstance(key, str) and key.startswith(marker)):
            continue
        for team_id in (slot_teams.get(key) or []):
            if team_id is not None:
                prefix_gf_teams.add(int(team_id))
        winner = slot_winners.get(key)
        if winner is not None:
            prefix_gf_teams.add(int(winner))

    for key in list(slot_winners):
        if isinstance(key, str) and key.startswith(marker):
            slot_winners.pop(key, None)
            series_wins.pop(key, None)
            slot_teams.pop(key, None)
    for key in list(slot_teams):
        if isinstance(key, str) and key.startswith(marker):
            slot_teams.pop(key, None)
    gf_pair_losses = state.setdefault("gf_pair_losses", {})
    for key in list(gf_pair_losses):
        if isinstance(key, str) and key.startswith(marker):
            gf_pair_losses.pop(key, None)

    # Rebuild loss counts from remaining (non-this-prefix-GF) results.
    loss_counts: dict[str, int] = {}
    if state.get("split_entry_losers_seeded"):
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        _apply_split_entry_opening_losses(config, entries, loss_counts)
    for slot_key, winner_id in slot_winners.items():
        teams = slot_teams.get(slot_key)
        if not teams or teams[0] is None or teams[1] is None:
            continue
        loser_id = teams[1] if teams[0] == winner_id else teams[0]
        if loser_id is None:
            continue
        loss_counts[str(loser_id)] = loss_counts.get(str(loser_id), 0) + 1
    config["loss_counts"] = loss_counts

    drop_ids = {int(w_id), int(m_id), int(l_id)} | prefix_gf_teams
    kept = [team_id for team_id in (state.get("champion_team_ids") or []) if int(team_id) not in drop_ids]
    single = state.get("champion_team_id")
    if single is not None and int(single) not in drop_ids and int(single) not in {int(x) for x in kept}:
        kept.append(int(single))
    state["champion_team_ids"] = kept
    state["champion_team_id"] = kept[0] if len(kept) == 1 else None

    by_prefix = state.setdefault("triple_finals_by_prefix", {})
    by_prefix.pop(prefix, None)
    if prefix == "":
        state.pop("triple_finals_phase", None)
        state.pop("triple_finals_challenger", None)
        state.pop("triple_finals_next_slot", None)
        state.pop("triple_finals_advance_wave", None)
        state.pop("triple_finals_w", None)
        state.pop("triple_finals_m", None)
        state.pop("triple_finals_l", None)

    prefix_team_ids = drop_ids
    for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all():
        if entry.team_id not in prefix_team_ids:
            continue
        losses = loss_counts.get(str(entry.team_id), 0)
        if losses >= 3:
            entry.status = "eliminated"
        elif entry.status in {"champion", "eliminated"}:
            entry.status = "active"

    _prepare_triple_elim_finals_for_prefix(blueprint, config, state, prefix)
    waves = config.get("me_waves") or blueprint.waves
    gf1 = f"{prefix}GF-M1"
    for index, wave in enumerate(waves):
        if gf1 in wave:
            current = int(state.get("current_wave_index", 0))
            if index <= current:
                state["current_wave_index"] = index
            break
    _mirror_legacy_triple_finals_keys(state)


def repair_triple_elim_finals_if_needed(
    db: Session,
    stage: TournamentStage,
    blueprint: BracketBlueprint,
    config: dict[str, Any],
) -> bool:
    """Reset wrongly completed (or in-progress) triple-elim finals to M vs L opener.

    Legacy finals were W vs L1 champ and ignored the L2 champ. When the lower-
    bracket winner never appeared in a GF series, wipe GF results and rewind so
    the loss-count finals can be replayed correctly. Runs per independent prefix.
    """
    if stage.format != "triple_elim":
        return False

    migrated = False
    if _legacy_triple_elim_gf_needs_migration(config, stage.format):
        _migrate_triple_elim_grand_final_slots(stage, config)
        config = stage.config or {}
        blueprint = load_blueprint_from_config(config)
        migrated = True

    state = _me_state(config)
    changed = migrated
    any_prefix_rewound = False
    earliest_gf1_index: int | None = None

    for prefix in _independent_bracket_prefixes(config):
        slot_winners = state.get("slot_winners") or {}
        l2_final = _losers_bracket_final_key(blueprint, "L2", prefix)
        l1_final = _losers_bracket_final_key(blueprint, "L1", prefix)
        w_final = _winners_bracket_final_key(blueprint, prefix)
        if not l2_final or not l1_final:
            continue
        l_id = slot_winners.get(l2_final)
        m_id = slot_winners.get(l1_final)
        w_id = slot_winners.get(w_final)
        if l_id is None or m_id is None or w_id is None:
            continue
        l_id, m_id, w_id = int(l_id), int(m_id), int(w_id)

        bucket = _triple_finals_snapshot(state, prefix)
        gf_keys = _gf_keys_for_prefix(state, prefix)
        prefix_champion = _prefix_has_triple_elim_champion(state, prefix, blueprint)
        if not gf_keys and not prefix_champion:
            if not bucket.get("phase"):
                _prepare_triple_elim_finals_for_prefix(blueprint, config, state, prefix)
                if _triple_finals_snapshot(state, prefix).get("phase"):
                    changed = True
            continue

        gf_team_ids: set[int] = set()
        for key in gf_keys:
            teams = (state.get("slot_teams") or {}).get(key) or []
            for team_id in teams:
                if team_id is not None:
                    gf_team_ids.add(int(team_id))
            winner = slot_winners.get(key)
            if winner is not None:
                gf_team_ids.add(int(winner))

        opener_teams = set((state.get("slot_teams") or {}).get(f"{prefix}GF-M1") or [])
        opener_ok = opener_teams == {m_id, l_id} or opener_teams == {l_id, m_id}
        if opener_ok and not bucket.get("phase"):
            _prepare_triple_elim_finals_for_prefix(blueprint, config, state, prefix)
            bucket = _triple_finals_snapshot(state, prefix)
            changed = True
        phase = bucket.get("phase")
        mid_finals_phases = {
            "finals",
            "challenger_vs_w",
            "ml_rematch",
            "ml_opener",
            "complete",
        }
        needs_repair = (gf_keys and l_id not in gf_team_ids) or (
            gf_keys and not opener_ok and phase not in mid_finals_phases
        )
        if (
            not needs_repair
            and phase in {"ml_opener", "finals"}
            and opener_ok
            and not prefix_champion
        ):
            healed = False
            if stage.status == "complete":
                stage.status = "in_progress"
                healed = True
            tournament = db.get(Tournament, stage.tournament_id)
            if tournament is not None and tournament.status == "complete":
                tournament.status = "in_progress"
                healed = True
            if healed:
                changed = True
            continue
        if not needs_repair:
            continue

        _rewind_triple_elim_finals_for_prefix(
            db, stage, blueprint, config, prefix, w_id=int(w_id), m_id=int(m_id), l_id=int(l_id)
        )
        state = _me_state(config)
        any_prefix_rewound = True
        changed = True

    if any_prefix_rewound:
        stage.status = "in_progress"
        tournament = db.get(Tournament, stage.tournament_id)
        if tournament is not None and tournament.status == "complete":
            tournament.status = "in_progress"
        if _legacy_triple_elim_gf_needs_migration(config, stage.format):
            _migrate_triple_elim_grand_final_slots(stage, config)
            config = stage.config or {}
            state = _me_state(config)
            blueprint = load_blueprint_from_config(config)
        waves = config.get("me_waves") or blueprint.waves
        for prefix in _independent_bracket_prefixes(config):
            gf1 = f"{prefix}GF-M1"
            if gf1 not in (state.get("slot_winners") or {}) and f"{prefix}GF-M1" in (
                state.get("slot_teams") or {}
            ):
                for index, wave in enumerate(waves):
                    if gf1 in wave:
                        if earliest_gf1_index is None or index < earliest_gf1_index:
                            earliest_gf1_index = index
                        break
        if earliest_gf1_index is not None:
            state["current_wave_index"] = earliest_gf1_index
        _mirror_legacy_triple_finals_keys(state)

    if changed:
        _save_stage_config(stage, config)
        db.flush()
        return True
    if repair_triple_elim_waves_if_needed(stage, config):
        return True
    return False


def sync_multi_elim_entry_statuses(db: Session) -> bool:
    """Rebuild loss counts from bracket results and fix stale active entries.

    Scans multi-elim stages (DE/TE and independent SE with me_slots), recomputes
    each team's loss count from completed bracket slots, and updates statuses.
    """
    changed = False
    stages = db.scalars(
        select(TournamentStage).where(
            TournamentStage.format.in_(["single_elim", "double_elim", "triple_elim"])
        )
    ).all()
    for stage in stages:
        config = dict(stage.config or {})
        if stage.format == "single_elim" and not config.get("me_slots"):
            continue
        me_state = config.setdefault("me_state", {})
        loss_limit = _elimination_loss_limit(stage.format)
        if loss_limit is None:
            continue

        slot_winners = me_state.get("slot_winners", {})
        slot_teams = me_state.get("slot_teams", {})
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        loss_counts: dict[str, int] = {}
        # Split-entry starters open one/two losses down; baseline is seeded state.
        if me_state.get("split_entry_losers_seeded"):
            _apply_split_entry_opening_losses(config, entries, loss_counts)
        for slot_key, winner_id in slot_winners.items():
            teams = slot_teams.get(slot_key)
            if not teams or teams[0] is None or teams[1] is None:
                continue
            loser_id = teams[1] if teams[0] == winner_id else teams[0]
            if loser_id is None:
                continue
            loss_counts[str(loser_id)] = loss_counts.get(str(loser_id), 0) + 1

        if loss_counts != config.get("loss_counts"):
            config["loss_counts"] = loss_counts
            stage.config = config
            flag_modified(stage, "config")
            changed = True

        champion_ids = set(_champion_team_ids(me_state))
        for entry in entries:
            losses = loss_counts.get(str(entry.team_id), 0)
            if stage.status == "complete" and entry.team_id in champion_ids:
                if entry.status != "champion":
                    entry.status = "champion"
                    changed = True
            elif losses >= loss_limit and entry.status != "eliminated":
                entry.status = "eliminated"
                changed = True
            elif stage.status == "complete" and entry.status == "active":
                entry.status = "eliminated"
                changed = True
            elif (
                stage.status != "complete"
                and losses < loss_limit
                and entry.team_id not in champion_ids
                and entry.status in {"eliminated", "champion"}
            ):
                # Stale status from a rewound/interrupted bracket: the recorded
                # results do not support elimination, so restore the entry.
                entry.status = "active"
                changed = True

    if changed:
        db.flush()
    return changed
