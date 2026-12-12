# =============================================================================
# FILE GUIDE — multi_elim_bracket.py
# =============================================================================
#
# WHAT THIS FILE DOES (plain English):
#   This file draws the "map" of a double- or triple-elimination tournament
#   before any games are played. Think of it like printing a blank bracket
#   poster: every box (match slot) is labeled, arrows show where winners and
#   losers go next, and the poster is divided into "waves" — groups of matches
#   that can happen at the same time because they do not depend on each other.
#
# KEY IDEAS:
#   • Winners bracket (W): lose once and you drop into a losers bracket.
#   • Losers bracket (L, L1, L2): teams fight to stay alive after a loss.
#   • Double elimination: one losers bracket; lose twice and you are out.
#   • Triple elimination: two losers brackets (L1 then L2); lose three times.
#   • Grand Final (GF): the last showdown between the winners-bracket champion
#     and the last team standing from the losers side.
#   • Wave: a batch of matches scheduled together; later waves wait for
#     earlier results.
#
# WHAT THIS FILE DOES NOT DO:
#   It does not simulate games, assign real team names, or update scores.
#   It only builds the structure. The companion file multi_elim_sim.py runs
#   the tournament using the blueprint produced here.
#
# MAIN ENTRY POINTS:
#   build_double_elim_blueprint(team_count)  — 8-team-style double-elim map
#   build_triple_elim_blueprint(team_count)   — triple-elim map
#   blueprint_for_format(format, team_count)  — picks the right builder
#   blueprint_to_config / load_blueprint_from_config — save/load the map
#
# =============================================================================

"""Winners/losers bracket graph generation for double & triple elimination."""

from __future__ import annotations

# -----------------------------------------------------------------------------
# Imports
# -----------------------------------------------------------------------------

import math
from dataclasses import dataclass, field
from typing import Any, Literal

# -----------------------------------------------------------------------------
# Type Aliases
# -----------------------------------------------------------------------------

SourceKind = Literal["seed", "winner", "loser", "none"]
"""How a team arrives at a match slot: initial seed, winner of another slot,
loser of another slot, or no team (bye / TBD)."""


# -----------------------------------------------------------------------------
# Data Types — describing one slot and the full bracket map
# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ParticipantSource:
    """Describes where one side of a match gets its team from.

    A match always has two sides (source_a and source_b). Each side is either
  an opening seed number, the winner of a previous match, the loser of a
    previous match, or empty (none).
    """

    kind: SourceKind
    slot: str | None = None
    seed: int | None = None


@dataclass
class BracketSlotDef:
    """One match box on the bracket poster.

    Attributes:
        key: Unique name like "W-R2-M3" (winners, round 2, match 3).
        tree: Which bracket this slot belongs to: W, L, L1, L2, or GF.
        round: Round number within that tree.
        match: Match index within that round.
        wave: Scheduling batch number (filled in after the map is built).
        source_a / source_b: Where each competitor comes from.
        loser_to: Where the loser of this match is sent (losers bracket slot).
    """

    key: str
    tree: str
    round: int
    match: int
    wave: int
    source_a: ParticipantSource
    source_b: ParticipantSource
    loser_to: str | None = None


@dataclass
class BracketBlueprint:
    """The complete blank bracket: all slots, wave schedule, and format info.

    This is the finished "poster" that multi_elim_sim.py uses to run games.
    """

    format: str
    team_count: int
    slots: dict[str, BracketSlotDef]
    waves: list[list[str]]
    grand_final_slots: list[str] = field(default_factory=list)


# -----------------------------------------------------------------------------
# Bracket Size Helpers
# -----------------------------------------------------------------------------


def bracket_size_for(team_count: int) -> int:
    """Return the smallest power-of-two bracket that fits all teams.

    Tournaments need a bracket size of 2, 4, 8, 16, etc. Extra seeds become
    byes in round one. For example, 6 teams play in an 8-team bracket.
    """
    if team_count <= 1:
        return 2
    return 1 << math.ceil(math.log2(team_count))


# -----------------------------------------------------------------------------
# Internal Key and Match-Count Helpers
# -----------------------------------------------------------------------------


def _slot_key(tree: str, round_number: int, match_index: int) -> str:
    """Build a standard slot name like W-R2-M3 from tree, round, and match."""
    return f"{tree}-R{round_number}-M{match_index}"


def _winner_round_match_counts(k: int) -> list[int]:
    """How many matches exist in each round of the winners bracket.

    For an 8-team bracket (k=3), winners rounds have 4, 2, 1 matches.
    k is log2 of bracket size.
    """
    return [2 ** (k - index) for index in range(1, k + 1)]


def _loser_round_match_counts(k: int) -> list[int]:
    """How many matches exist in each round of a standard losers bracket.

    Losers brackets alternate between "drop-in" rounds (new losers arrive from
    the winners bracket) and "consolidation" rounds (losers-bracket survivors
    play each other). The pattern halves match counts every two rounds.
    """
    if k <= 1:
        return []
    return [2 ** (k - 2 - (index - 1) // 2) for index in range(1, 2 * (k - 1) + 1)]


def _wr1_loser_partner(match_index: int, match_count: int) -> int:
    """Find the paired winners-R1 match for cross-bracket seeding (unused helper).

    Kept for potential custom seeding layouts; standard builds pair seeds
    symmetrically in _build_winners_tree instead.
    """
    if match_count <= 2:
        return match_index ^ 1 if match_index % 2 == 1 else match_index - 1
    if match_index % 2 == 1:
        return match_count - (match_index // 2)
    return match_count - (match_index // 2) + 1


# -----------------------------------------------------------------------------
# Winners Tree Construction
# -----------------------------------------------------------------------------


def _build_winners_tree(k: int, *, tree: str = "W") -> dict[str, BracketSlotDef]:
    """Create every match slot in the winners bracket.

    Round 1 uses NCAA locked-bracket seed placement (same 1-vs-mirror matchup
    set as classic 1vN, ordered so adjacent fixed-tree feeders keep seed 1
    opposite seed 2). Later rounds pair winners of adjacent prior matches.
    """
    from backend.sim.playoff_bracket import ncaa_bracket_seed_order

    slots: dict[str, BracketSlotDef] = {}
    counts = _winner_round_match_counts(k)
    for round_index, match_count in enumerate(counts, start=1):
        for match_index in range(1, match_count + 1):
            key = _slot_key(tree, round_index, match_index)
            if round_index == 1:
                # Plain: NCAA slot order — M1=1vN, M2=N/2 vs N/2+1, … so fixed-tree
                # semis are 1v4 / 2v3 (not 1v2) when favorites win and reseed is off.
                seed_order = ncaa_bracket_seed_order(match_count * 2)
                pair_start = 2 * (match_index - 1)
                source_a = ParticipantSource("seed", seed=seed_order[pair_start])
                source_b = ParticipantSource("seed", seed=seed_order[pair_start + 1])
            else:
                # Plain: Later rounds feed from the two child matches below this slot.
                source_a = ParticipantSource("winner", slot=_slot_key(tree, round_index - 1, match_index * 2 - 1))
                source_b = ParticipantSource("winner", slot=_slot_key(tree, round_index - 1, match_index * 2))
            slots[key] = BracketSlotDef(
                key=key,
                tree=tree,
                round=round_index,
                match=match_index,
                wave=0,
                source_a=source_a,
                source_b=source_b,
            )
    return slots


# -----------------------------------------------------------------------------
# Losers Tree Construction and Drop Routing
# -----------------------------------------------------------------------------


def _source_tree_round_counts(slots: dict[str, BracketSlotDef], source_tree: str) -> list[int]:
    """Match counts per round for an already-built source tree (e.g. L1)."""
    max_round = max((slot.round for slot in slots.values() if slot.tree == source_tree), default=0)
    return [
        sum(1 for slot in slots.values() if slot.tree == source_tree and slot.round == round_number)
        for round_number in range(1, max_round + 1)
    ]


def _pair_indices(count: int) -> list[tuple[int | None, int | None]]:
    """Pair 1-based indices into (a, b) tuples; odd leftover becomes (n, None) bye."""
    pairs: list[tuple[int | None, int | None]] = []
    index = 1
    while index <= count:
        if index + 1 <= count:
            pairs.append((index, index + 1))
            index += 2
        else:
            pairs.append((index, None))
            index += 1
    return pairs


def _build_second_losers_tree(
    *,
    tree: str,
    source_tree: str,
    slots: dict[str, BracketSlotDef],
) -> dict[str, BracketSlotDef]:
    """Build the second-losers bracket (L2) from the real L1 match list.

    Unlike a W→L losers tree, L1 is not a power-of-two winners cascade, so L2
    cannot clone ``_loser_round_match_counts(k)``. Instead each L1 round's losers
    are absorbed into live L2 slots (pair new drops, merge with survivors, or
    consolidate when drops are fewer than survivors). Every L1 match — including
    the L1 final — receives a ``loser_to`` into a live L2 slot. Genuine byes
    (e.g. 4-team L2-R1) use ``source_b=none``; no phantom L1 feeders are emitted.
    """
    source_counts = _source_tree_round_counts(slots, source_tree)
    if not source_counts:
        return {}

    loser_slots: dict[str, BracketSlotDef] = {}
    # Survivor descriptors: (l2_round, match_index) of prior L2 slots.
    survivors: list[tuple[int, int]] = []
    l2_round = 0

    def _add_slot(
        round_number: int,
        match_index: int,
        source_a: ParticipantSource,
        source_b: ParticipantSource,
    ) -> str:
        key = _slot_key(tree, round_number, match_index)
        loser_slots[key] = BracketSlotDef(
            key=key,
            tree=tree,
            round=round_number,
            match=match_index,
            wave=0,
            source_a=source_a,
            source_b=source_b,
        )
        for source in (source_a, source_b):
            if source.kind == "loser" and source.slot:
                feeder = slots.get(source.slot)
                if feeder is not None:
                    feeder.loser_to = key
        return key

    def _loser_src(src_round: int, match_index: int) -> ParticipantSource:
        return ParticipantSource("loser", slot=_slot_key(source_tree, src_round, match_index))

    def _winner_src(prior_round: int, match_index: int) -> ParticipantSource:
        return ParticipantSource("winner", slot=_slot_key(tree, prior_round, match_index))

    def _consolidate_survivors_to(target: int) -> None:
        nonlocal l2_round, survivors
        while len(survivors) > target:
            l2_round += 1
            pairs = _pair_indices(len(survivors))
            new_survivors: list[tuple[int, int]] = []
            for match_index, (left, right) in enumerate(pairs, start=1):
                assert left is not None
                left_round, left_match = survivors[left - 1]
                source_a = _winner_src(left_round, left_match)
                if right is None:
                    source_b = ParticipantSource("none")
                else:
                    right_round, right_match = survivors[right - 1]
                    source_b = _winner_src(right_round, right_match)
                _add_slot(l2_round, match_index, source_a, source_b)
                new_survivors.append((l2_round, match_index))
            survivors = new_survivors

    for src_round, n_new in enumerate(source_counts, start=1):
        if not survivors:
            # Opening drop-in: pair this L1 round's losers (bye if odd / single).
            l2_round += 1
            pairs = _pair_indices(n_new)
            new_survivors = []
            for match_index, (left, right) in enumerate(pairs, start=1):
                assert left is not None
                source_a = _loser_src(src_round, left)
                source_b = (
                    ParticipantSource("none")
                    if right is None
                    else _loser_src(src_round, right)
                )
                _add_slot(l2_round, match_index, source_a, source_b)
                new_survivors.append((l2_round, match_index))
            survivors = new_survivors
            continue

        n_survivors = len(survivors)
        if n_new > n_survivors:
            # Pair new L1 losers among themselves, then merge with prior L2 survivors.
            l2_round += 1
            pairs = _pair_indices(n_new)
            new_side: list[tuple[int, int]] = []
            for match_index, (left, right) in enumerate(pairs, start=1):
                assert left is not None
                source_a = _loser_src(src_round, left)
                source_b = (
                    ParticipantSource("none")
                    if right is None
                    else _loser_src(src_round, right)
                )
                _add_slot(l2_round, match_index, source_a, source_b)
                new_side.append((l2_round, match_index))
            while len(survivors) != len(new_side):
                if len(survivors) > len(new_side):
                    _consolidate_survivors_to(len(new_side))
                else:
                    # Consolidate the larger new-side down to the survivor count.
                    saved = survivors
                    survivors = new_side
                    _consolidate_survivors_to(len(saved))
                    new_side = survivors
                    survivors = saved
            l2_round += 1
            merged: list[tuple[int, int]] = []
            for match_index, ((left_round, left_match), (right_round, right_match)) in enumerate(
                zip(survivors, new_side), start=1
            ):
                _add_slot(
                    l2_round,
                    match_index,
                    _winner_src(left_round, left_match),
                    _winner_src(right_round, right_match),
                )
                merged.append((l2_round, match_index))
            survivors = merged
        elif n_new == n_survivors:
            l2_round += 1
            merged = []
            for match_index in range(1, n_new + 1):
                left_round, left_match = survivors[match_index - 1]
                _add_slot(
                    l2_round,
                    match_index,
                    _winner_src(left_round, left_match),
                    _loser_src(src_round, match_index),
                )
                merged.append((l2_round, match_index))
            survivors = merged
        else:
            # Fewer drops than survivors: consolidate, then survivor-vs-drop.
            _consolidate_survivors_to(n_new)
            l2_round += 1
            merged = []
            for match_index in range(1, n_new + 1):
                left_round, left_match = survivors[match_index - 1]
                _add_slot(
                    l2_round,
                    match_index,
                    _winner_src(left_round, left_match),
                    _loser_src(src_round, match_index),
                )
                merged.append((l2_round, match_index))
            survivors = merged

    _consolidate_survivors_to(1)
    return loser_slots


def _build_losers_tree(
    k: int,
    *,
    tree: str,
    source_tree: str,
    slots: dict[str, BracketSlotDef],
) -> dict[str, BracketSlotDef]:
    """Create every match slot in one losers bracket and wire loser drops.

    Losers bracket structure:
      - Odd rounds (except patterns): often receive fresh losers from source_tree.
      - Even rounds: survivors from the previous L-round plus new drop-ins.
      - The final L-round winner faces the W-bracket champion in the Grand Final.
    """
    if k <= 1:
        return {}

    loser_slots: dict[str, BracketSlotDef] = {}
    wr_counts = _winner_round_match_counts(k)
    lr_counts = _loser_round_match_counts(k)

    def _loser_source(slot_key: str) -> ParticipantSource:
        """Loser feed, or none when the feeder slot was never built (L2 from smaller L1)."""
        if slot_key in slots or slot_key in loser_slots:
            return ParticipantSource("loser", slot=slot_key)
        return ParticipantSource("none")

    def _winner_source(slot_key: str) -> ParticipantSource:
        """Winner feed, or none when the feeder slot was never built."""
        if slot_key in slots or slot_key in loser_slots:
            return ParticipantSource("winner", slot=slot_key)
        return ParticipantSource("none")

    for lr_round, match_count in enumerate(lr_counts, start=1):
        for match_index in range(1, match_count + 1):
            key = _slot_key(tree, lr_round, match_index)
            if lr_round == 1:
                # Plain: L-round 1 pairs losers from two adjacent source-tree R1 matches.
                # When the source tree is itself a losers bracket (L1→L2), it has fewer
                # R1 matches than W, so the second feeder is often missing → bye / vacated.
                source_a = _loser_source(_slot_key(source_tree, 1, match_index * 2 - 1))
                source_b = _loser_source(_slot_key(source_tree, 1, match_index * 2))
            elif lr_round % 2 == 0:
                # Plain: Even L-rounds combine an L survivor with a fresh drop from source_tree.
                wr_round = lr_round // 2 + 1
                source_a = _winner_source(_slot_key(tree, lr_round - 1, match_index))
                if match_index <= wr_counts[wr_round - 1]:
                    source_b = _loser_source(_slot_key(source_tree, wr_round, match_index))
                else:
                    source_b = ParticipantSource("none")
            else:
                # Plain: Odd L-rounds (after round 1) pair two survivors from the prior L-round.
                source_a = _winner_source(_slot_key(tree, lr_round - 1, match_index * 2 - 1))
                source_b = _winner_source(_slot_key(tree, lr_round - 1, match_index * 2))
            loser_slots[key] = BracketSlotDef(
                key=key,
                tree=tree,
                round=lr_round,
                match=match_index,
                wave=0,
                source_a=source_a,
                source_b=source_b,
            )

    # Plain: Stamp loser_to on source_tree slots so sim knows where losers land.
    for wr_round, match_count in enumerate(wr_counts, start=1):
        for match_index in range(1, match_count + 1):
            source_key = _slot_key(source_tree, wr_round, match_index)
            source_slot = slots.get(source_key)
            if source_slot is None:
                continue
            if source_slot.loser_to is None:
                if wr_round == len(wr_counts):
                    source_slot.loser_to = _slot_key(tree, len(lr_counts), 1)
                elif wr_round == 1:
                    source_slot.loser_to = _slot_key(tree, 1, (match_index + 1) // 2)
                else:
                    source_slot.loser_to = _slot_key(tree, wr_round * 2 - 2, match_index)

    return loser_slots


# -----------------------------------------------------------------------------
# Wave Scheduling — grouping matches that can run in parallel
# -----------------------------------------------------------------------------


def independent_prefix_for_slot(slot_key: str) -> str:
    """Return ``B{n}-`` prefix when slot is in an independent mini-bracket."""
    if not slot_key:
        return ""
    head, _, _rest = slot_key.partition("-")
    if head.startswith("B") and head[1:].isdigit():
        return f"{head}-"
    return ""


def is_grand_final_slot_key(slot_key: str) -> bool:
    """True for ``GF-M*`` and independent ``B{n}-GF-M*`` keys."""
    rest = slot_key[len(independent_prefix_for_slot(slot_key)) :]
    return rest.startswith("GF-")


def _slot_dependency_wave(slot: BracketSlotDef, slots: dict[str, BracketSlotDef], memo: dict[str, int]) -> int:
    """Compute the earliest wave number this slot can be played.

    A slot's wave is one more than the latest wave of its feeder matches.
    Seeds are wave 0 feeders, so their matches land in wave 1.
    """
    if slot.key in memo:
        return memo[slot.key]
    dep_waves = [0]
    for source in (slot.source_a, slot.source_b):
        if source.kind == "seed":
            dep_waves.append(0)
        elif source.kind in {"winner", "loser"} and source.slot:
            dependency = slots.get(source.slot)
            if dependency is not None:
                dep_waves.append(_slot_dependency_wave(dependency, slots, memo))
    memo[slot.key] = max(dep_waves) + 1
    return memo[slot.key]


def _schedule_waves_from_dependencies(slots: dict[str, BracketSlotDef]) -> list[list[str]]:
    """Group all slots into ordered waves based on dependency depth.

    Returns a list like [["W-R1-M1", "W-R1-M2", ...], ["L-R1-M1", ...], ...]
    where each inner list is one batch of simultaneous matches.
    Independent mini-brackets sequence ``B{n}-GF-M1`` then ``B{n}-GF-M2``…
    per prefix so prefixed rebuilds do not drop grand finals.
    """
    memo: dict[str, int] = {}
    prefixes: list[str] = []
    seen_prefixes: set[str] = set()
    for key, slot in slots.items():
        if slot.tree != "GF":
            continue
        prefix = independent_prefix_for_slot(key)
        if prefix not in seen_prefixes:
            seen_prefixes.add(prefix)
            prefixes.append(prefix)
    if not prefixes:
        prefixes = [""]

    def _is_gf_opener(key: str) -> bool:
        prefix = independent_prefix_for_slot(key)
        return key == f"{prefix}GF-M1"

    wave_by_slot = {
        key: _slot_dependency_wave(slot, slots, memo)
        for key, slot in slots.items()
        if slot.tree != "GF" or _is_gf_opener(key)
    }
    # Plain: each subsequent grand-final series plays one wave after the prior GF slot.
    for prefix in prefixes:
        prior_gf = f"{prefix}GF-M1"
        match_index = 2
        while True:
            gf_key = f"{prefix}GF-M{match_index}"
            if gf_key not in slots:
                break
            wave_by_slot[gf_key] = wave_by_slot.get(prior_gf, 1) + 1
            prior_gf = gf_key
            match_index += 1

    grouped: dict[int, list[str]] = {}
    for slot_key, wave in wave_by_slot.items():
        grouped.setdefault(wave, []).append(slot_key)

    return [grouped[index] for index in sorted(grouped)]


# -----------------------------------------------------------------------------
# Blueprint Builders — double and triple elimination
# -----------------------------------------------------------------------------


def build_double_elim_blueprint(
    team_count: int,
    *,
    no_grand_finals: bool = False,
) -> BracketBlueprint:
    """Build a complete double-elimination bracket map.

    Creates winners bracket (W), losers bracket (L), Grand Final (GF-M1), and
    optional bracket-reset match (GF-M2). When ``no_grand_finals`` is set, GF
    slots are omitted so WB and LB final winners are both terminal qualifiers.
    """
    bracket_size = bracket_size_for(team_count)
    k = int(math.log2(bracket_size))
    slots = _build_winners_tree(k, tree="W")
    slots.update(_build_losers_tree(k, tree="L", source_tree="W", slots=slots))

    grand_final_slots: list[str] = []
    if not no_grand_finals:
        gf_key = "GF-M1"
        slots[gf_key] = BracketSlotDef(
            key=gf_key,
            tree="GF",
            round=1,
            match=1,
            wave=0,
            # Plain: Grand Final pits W-bracket champion vs L-bracket survivor.
            source_a=ParticipantSource("winner", slot=_slot_key("W", k, 1)),
            source_b=ParticipantSource("winner", slot=_slot_key("L", len(_loser_round_match_counts(k)), 1))
            if k > 1
            else ParticipantSource("none"),
        )

        gf_reset = "GF-M2"
        slots[gf_reset] = BracketSlotDef(
            key=gf_reset,
            tree="GF",
            round=2,
            match=1,
            wave=0,
            # Plain: Reset match teams are filled at runtime, not from the static tree.
            source_a=ParticipantSource("none"),
            source_b=ParticipantSource("none"),
        )
        grand_final_slots = [gf_key, gf_reset]

    waves = _schedule_waves_from_dependencies(slots)

    return BracketBlueprint(
        format="double_elim",
        team_count=bracket_size,
        slots=slots,
        waves=waves,
        grand_final_slots=grand_final_slots,
    )


def build_triple_elim_blueprint(team_count: int) -> BracketBlueprint:
    """Build a complete triple-elimination bracket map.

    Creates W, first losers bracket (L1), second losers bracket (L2), and
    Grand Final slots. GF-M1 sources default to M (L1) vs L (L2); runtime
    pairing may reseat the opener to the two highest-loss finalists (SIM-351).
    Extra GF slots are filled at runtime from the loss-based pairing rules.
    """
    bracket_size = bracket_size_for(team_count)
    k = int(math.log2(bracket_size))
    slots = _build_winners_tree(k, tree="W")
    slots.update(_build_losers_tree(k, tree="L1", source_tree="W", slots=slots))
    # Plain: L2 is sized from L1's real slots (not a cloned W-sized losers tree).
    slots.update(_build_second_losers_tree(tree="L2", source_tree="L1", slots=slots))

    def _tree_final_key(tree_name: str) -> str | None:
        tree_slots = [slot for slot in slots.values() if slot.tree == tree_name]
        if not tree_slots:
            return None
        final = max(tree_slots, key=lambda slot: (slot.round, slot.match))
        return final.key

    l1_final = _tree_final_key("L1")
    l2_final = _tree_final_key("L2")

    # GF-M1: middle-bracket champ (L1) vs lower-bracket champ (L2).
    # GF-M2..GF-M5: runtime-filled rematch / challenger-vs-W series.
    grand_final_slots: list[str] = []
    for match_index in range(1, 6):
        gf_key = f"GF-M{match_index}"
        grand_final_slots.append(gf_key)
        if match_index == 1 and l1_final and l2_final:
            source_a = ParticipantSource("winner", slot=l1_final)
            source_b = ParticipantSource("winner", slot=l2_final)
        else:
            source_a = ParticipantSource("none")
            source_b = ParticipantSource("none")
        slots[gf_key] = BracketSlotDef(
            key=gf_key,
            tree="GF",
            round=match_index,
            match=match_index,
            wave=0,
            source_a=source_a,
            source_b=source_b,
        )

    waves = _schedule_waves_from_dependencies(slots)

    for wave_index, wave in enumerate(waves, start=1):
        for slot_key in wave:
            if slot_key in slots:
                slots[slot_key].wave = wave_index

    return BracketBlueprint(
        format="triple_elim",
        team_count=bracket_size,
        slots=slots,
        waves=waves,
        grand_final_slots=grand_final_slots,
    )


# -----------------------------------------------------------------------------
# Public Factory and Serialization
# -----------------------------------------------------------------------------


def _remap_source(source: ParticipantSource, prefix: str, seed_map: dict[int, int]) -> ParticipantSource:
    """Prefix slot references and remap opening seeds for an independent bracket copy."""
    if source.kind == "seed" and source.seed is not None:
        return ParticipantSource("seed", seed=seed_map.get(source.seed, source.seed))
    if source.slot:
        return ParticipantSource(source.kind, slot=f"{prefix}{source.slot}")
    return ParticipantSource(source.kind)


# Opening-seed layouts for independent multi-bracket stages.
OPENING_SEED_STRIPED = "striped"
OPENING_SEED_CONTIGUOUS = "contiguous"
OPENING_SEED_WORLD_CUP_POTS = "world_cup_pots"


def striped_independent_opening_seed_maps(
    *,
    bracket_count: int,
    teams_per_bracket: int,
) -> list[dict[int, int]]:
    """Stripe global seeds 1..N across brackets (legacy layout).

    Bracket i gets global seeds i+1, i+1+N, i+1+2N, … mapped to local 1..K.
    """
    return [
        {
            local_seed: (local_seed - 1) * bracket_count + bracket_index + 1
            for local_seed in range(1, teams_per_bracket + 1)
        }
        for bracket_index in range(bracket_count)
    ]


def contiguous_independent_opening_seed_maps(
    *,
    bracket_count: int,
    teams_per_bracket: int,
) -> list[dict[int, int]]:
    """Place consecutive global seeds into each bracket (one source group per bracket).

    Bracket i gets global seeds (i*K+1)..((i+1)*K) as local 1..K.
    """
    return [
        {
            local_seed: bracket_index * teams_per_bracket + local_seed
            for local_seed in range(1, teams_per_bracket + 1)
        }
        for bracket_index in range(bracket_count)
    ]


def world_cup_pot_opening_seed_maps(
    *,
    bracket_count: int = 6,
    teams_per_bracket: int = 4,
) -> list[dict[int, int]]:
    """World Cup Stage 3 pot layout for six 4-team brackets.

    Global seeds 1..24 are already ordered by Stage-2 strength (pool finish
    bands). Split into three tiers of 8:

      tier 1 = seeds 1–8, tier 2 = 9–16, tier 3 = 17–24

    Then allocate:

    - 4 brackets of composition (1, 2, 2, 3) using the highest-ranked 1's,
      all 2's, and the lowest-ranked 3's
    - 2 brackets of composition (1, 1, 3, 3) using the lowest-ranked 1's and
      the highest-ranked 3's

    Within each bracket local seeds follow strength: best→1 … worst→4 so the
    standard 1v4 / 2v3 opening pairs apply.
    """
    if bracket_count != 6 or teams_per_bracket != 4:
        raise ValueError("world_cup_pots allocation requires 6 brackets of 4 teams")

    tier1 = list(range(1, 9))
    tier2 = list(range(9, 17))
    tier3 = list(range(17, 25))

    # Special 1+1+3+3 brackets take the weakest four 1's and strongest four 3's.
    special_ones = tier1[4:]  # 5,6,7,8
    special_threes = tier3[:4]  # 17,18,19,20
    regular_ones = tier1[:4]  # 1,2,3,4
    regular_threes = tier3[4:]  # 21,22,23,24

    maps: list[dict[int, int]] = []
    for index in range(4):
        one = regular_ones[index]
        two_a = tier2[index * 2]
        two_b = tier2[index * 2 + 1]
        three = regular_threes[index]
        # Local 1=tier1, 2/3=tier2 (stronger first), 4=tier3
        maps.append({1: one, 2: two_a, 3: two_b, 4: three})

    for index in range(2):
        one_a = special_ones[index * 2]
        one_b = special_ones[index * 2 + 1]
        three_a = special_threes[index * 2]
        three_b = special_threes[index * 2 + 1]
        # Local 1/2 = tier1s, 3/4 = tier3s (stronger of each band first)
        maps.append({1: one_a, 2: one_b, 3: three_a, 4: three_b})

    return maps


def independent_opening_seed_maps(
    *,
    bracket_count: int,
    teams_per_bracket: int,
    allocation: str | None = None,
) -> list[dict[int, int]]:
    """Pick per-bracket local→global opening seed maps for an allocation mode."""
    mode = (allocation or OPENING_SEED_STRIPED).strip().lower()
    if mode == OPENING_SEED_WORLD_CUP_POTS:
        return world_cup_pot_opening_seed_maps(
            bracket_count=bracket_count,
            teams_per_bracket=teams_per_bracket,
        )
    if mode == OPENING_SEED_CONTIGUOUS:
        return contiguous_independent_opening_seed_maps(
            bracket_count=bracket_count,
            teams_per_bracket=teams_per_bracket,
        )
    return striped_independent_opening_seed_maps(
        bracket_count=bracket_count,
        teams_per_bracket=teams_per_bracket,
    )


def opening_seeds_by_bracket(blueprint: BracketBlueprint) -> list[set[int]]:
    """Return the set of global opening seeds placed in each B{n}- bracket."""
    by_bracket: dict[int, set[int]] = {}
    for key, slot in blueprint.slots.items():
        match = key.split("-", 1)
        if len(match) != 2 or not match[0].startswith("B"):
            continue
        try:
            bracket_index = int(match[0][1:])
        except ValueError:
            continue
        seeds = by_bracket.setdefault(bracket_index, set())
        for source in (slot.source_a, slot.source_b):
            if source.kind == "seed" and source.seed is not None:
                seeds.add(int(source.seed))
    if not by_bracket:
        return []
    return [by_bracket.get(index, set()) for index in range(max(by_bracket) + 1)]


def _merge_independent_bracket_copies(
    *,
    stage_format: str,
    bracket_count: int,
    teams_per_bracket: int,
    opening_seed_allocation: str | None,
    build_one,
) -> BracketBlueprint:
    """Prefix and wave-merge N identical mini-bracket blueprints (B{n}- keys)."""
    if bracket_count < 1:
        raise ValueError("bracket_count must be >= 1")
    if teams_per_bracket < 2 or bracket_size_for(teams_per_bracket) != teams_per_bracket:
        raise ValueError("teams_per_bracket must be a power of two >= 2")

    seed_maps = independent_opening_seed_maps(
        bracket_count=bracket_count,
        teams_per_bracket=teams_per_bracket,
        allocation=opening_seed_allocation,
    )

    merged_slots: dict[str, BracketSlotDef] = {}
    per_bracket_waves: list[list[list[str]]] = []
    grand_final_slots: list[str] = []

    for bracket_index in range(bracket_count):
        prefix = f"B{bracket_index}-"
        base = build_one()
        seed_map = seed_maps[bracket_index]
        for key, slot in base.slots.items():
            new_key = f"{prefix}{key}"
            loser_to = f"{prefix}{slot.loser_to}" if slot.loser_to else None
            merged_slots[new_key] = BracketSlotDef(
                key=new_key,
                tree=slot.tree,
                round=slot.round,
                match=slot.match,
                wave=slot.wave,
                source_a=_remap_source(slot.source_a, prefix, seed_map),
                source_b=_remap_source(slot.source_b, prefix, seed_map),
                loser_to=loser_to,
            )
        per_bracket_waves.append([[f"{prefix}{slot_key}" for slot_key in wave] for wave in base.waves])
        grand_final_slots.extend(f"{prefix}{gf_key}" for gf_key in base.grand_final_slots)

    max_waves = max((len(waves) for waves in per_bracket_waves), default=0)
    merged_waves: list[list[str]] = []
    for wave_index in range(max_waves):
        wave: list[str] = []
        for bracket_waves in per_bracket_waves:
            if wave_index < len(bracket_waves):
                wave.extend(bracket_waves[wave_index])
        if wave:
            merged_waves.append(wave)

    return BracketBlueprint(
        format=stage_format,
        team_count=bracket_count * teams_per_bracket,
        slots=merged_slots,
        waves=merged_waves,
        grand_final_slots=grand_final_slots,
    )


def build_single_elim_blueprint(team_count: int) -> BracketBlueprint:
    """Build a winners-bracket-only single-elimination map (no losers / GF)."""
    bracket_size = bracket_size_for(team_count)
    k = int(math.log2(bracket_size))
    slots = _build_winners_tree(k, tree="W")
    waves = _schedule_waves_from_dependencies(slots)
    return BracketBlueprint(
        format="single_elim",
        team_count=bracket_size,
        slots=slots,
        waves=waves,
        grand_final_slots=[],
    )


def build_independent_double_elim_blueprint(
    *,
    bracket_count: int,
    teams_per_bracket: int = 4,
    opening_seed_allocation: str | None = None,
    no_grand_finals: bool = False,
) -> BracketBlueprint:
    """Merge N independent double-elim brackets into one blueprint.

    Default opening seeds are striped across brackets. Pass
    ``opening_seed_allocation="world_cup_pots"`` for the World Cup Stage 3
    pot layout (4×(1,2,2,3) + 2×(1,1,3,3)), or ``"contiguous"`` for one
    consecutive seed block per bracket (group→bracket mapping).

    When ``no_grand_finals`` is set, each bracket omits GF and treats the
    winners-bracket final winner and losers-bracket final winner as dual
    qualifiers.
    """
    return _merge_independent_bracket_copies(
        stage_format="double_elim",
        bracket_count=bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        build_one=lambda: build_double_elim_blueprint(
            teams_per_bracket, no_grand_finals=no_grand_finals
        ),
    )


def build_independent_triple_elim_blueprint(
    *,
    bracket_count: int,
    teams_per_bracket: int = 4,
    opening_seed_allocation: str | None = None,
) -> BracketBlueprint:
    """Merge N independent triple-elim brackets into one blueprint (B{n}- keys)."""
    return _merge_independent_bracket_copies(
        stage_format="triple_elim",
        bracket_count=bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        build_one=lambda: build_triple_elim_blueprint(teams_per_bracket),
    )


def build_independent_single_elim_blueprint(
    *,
    bracket_count: int,
    teams_per_bracket: int = 4,
    opening_seed_allocation: str | None = None,
) -> BracketBlueprint:
    """Merge N independent winners-only single-elim brackets (B{n}- keys)."""
    return _merge_independent_bracket_copies(
        stage_format="single_elim",
        bracket_count=bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        build_one=lambda: build_single_elim_blueprint(teams_per_bracket),
    )


def blueprint_for_format(
    stage_format: str,
    team_count: int,
    *,
    independent_bracket_count: int | None = None,
    teams_per_bracket: int | None = None,
    opening_seed_allocation: str | None = None,
    no_grand_finals: bool = False,
) -> BracketBlueprint:
    """Pick the right blueprint builder based on tournament format string."""
    independent = independent_bracket_count is not None and independent_bracket_count > 1
    per_bracket = (
        teams_per_bracket or max(2, team_count // independent_bracket_count)
        if independent and independent_bracket_count
        else None
    )
    if stage_format == "double_elim" and independent and per_bracket is not None:
        return build_independent_double_elim_blueprint(
            bracket_count=independent_bracket_count,
            teams_per_bracket=per_bracket,
            opening_seed_allocation=opening_seed_allocation,
            no_grand_finals=no_grand_finals,
        )
    if stage_format == "triple_elim" and independent and per_bracket is not None:
        return build_independent_triple_elim_blueprint(
            bracket_count=independent_bracket_count,
            teams_per_bracket=per_bracket,
            opening_seed_allocation=opening_seed_allocation,
        )
    if stage_format == "single_elim" and independent and per_bracket is not None:
        return build_independent_single_elim_blueprint(
            bracket_count=independent_bracket_count,
            teams_per_bracket=per_bracket,
            opening_seed_allocation=opening_seed_allocation,
        )
    if stage_format == "triple_elim":
        return build_triple_elim_blueprint(team_count)
    if stage_format == "single_elim":
        return build_single_elim_blueprint(team_count)
    return build_double_elim_blueprint(team_count, no_grand_finals=no_grand_finals)


def blueprint_to_config(blueprint: BracketBlueprint) -> dict[str, Any]:
    """Convert a BracketBlueprint into a JSON-friendly dict for stage.config storage."""
    return {
        "me_format": blueprint.format,
        "me_team_count": blueprint.team_count,
        "me_slots": {
            key: {
                "tree": slot.tree,
                "round": slot.round,
                "match": slot.match,
                "wave": slot.wave,
                "source_a": {"kind": slot.source_a.kind, "slot": slot.source_a.slot, "seed": slot.source_a.seed},
                "source_b": {"kind": slot.source_b.kind, "slot": slot.source_b.slot, "seed": slot.source_b.seed},
                "loser_to": slot.loser_to,
            }
            for key, slot in blueprint.slots.items()
        },
        "me_waves": blueprint.waves,
        "me_grand_final_slots": blueprint.grand_final_slots,
        "me_state": {
            "current_wave_index": 0,
            "slot_teams": {},
            "slot_winners": {},
            "champion_team_id": None,
            "champion_team_ids": [],
            "grand_final_reset_needed": False,
            "grand_final_reset_needed_by_prefix": {},
        },
    }


def load_blueprint_from_config(config: dict[str, Any]) -> BracketBlueprint:
    """Rebuild a BracketBlueprint from a previously saved stage.config dict."""
    slots: dict[str, BracketSlotDef] = {}
    for key, payload in (config.get("me_slots") or {}).items():
        slots[key] = BracketSlotDef(
            key=key,
            tree=payload["tree"],
            round=int(payload["round"]),
            match=int(payload["match"]),
            wave=int(payload["wave"]),
            source_a=ParticipantSource(
                payload["source_a"]["kind"],
                slot=payload["source_a"].get("slot"),
                seed=payload["source_a"].get("seed"),
            ),
            source_b=ParticipantSource(
                payload["source_b"]["kind"],
                slot=payload["source_b"].get("slot"),
                seed=payload["source_b"].get("seed"),
            ),
            loser_to=payload.get("loser_to"),
        )
    return BracketBlueprint(
        format=config.get("me_format", "double_elim"),
        team_count=int(config.get("me_team_count", 8)),
        slots=slots,
        waves=list(config.get("me_waves") or []),
        grand_final_slots=list(config.get("me_grand_final_slots") or []),
    )


# -----------------------------------------------------------------------------
# Display Names — round titles for UI / API
# -----------------------------------------------------------------------------


def bracket_round_label(
    tree: str | None,
    round_number: int,
    max_round: int | None = None,
    *,
    winners_finals_label: str = "Winner Finals",
) -> str:
    """Human-readable round title for a bracket tree.

    Naming scheme:
      W: Round # → Quarterfinals → Semifinals → Winner Finals
         (classic single-elim passes winners_finals_label=\"Finals\")
      L / L2: Losers Round # → Losers Quarterfinals → Semifinals → Finals
      L1: Middle Round # → Middle Bracket Quarterfinals → Semifinals → Finals
      GF: Grand Finals (· Game N for reset / extra finals games)
    """
    tree_key = (tree or "W").upper()
    # Round 0 is the losers play-in. `0 or 1` would rename it as round 1.
    if round_number is None or round_number == "":
        round_number = 1
    else:
        round_number = int(round_number)

    if tree_key == "GF":
        if round_number <= 1:
            return "Grand Finals"
        return f"Grand Finals · Game {round_number}"

    names_from_end: list[str]
    early_prefix: str
    if tree_key == "L1":
        names_from_end = [
            "Middle Bracket Finals",
            "Middle Bracket Semifinals",
            "Middle Bracket Quarterfinals",
        ]
        early_prefix = "Middle Round"
    elif tree_key in {"L", "L2"}:
        names_from_end = [
            "Losers Finals",
            "Losers Semifinals",
            "Losers Quarterfinals",
        ]
        early_prefix = "Losers Round"
        if round_number <= 0:
            return "Losers Play-In"
    else:
        finals_label = (winners_finals_label or "Winner Finals").strip() or "Winner Finals"
        names_from_end = [finals_label, "Semifinals", "Quarterfinals"]
        early_prefix = "Round"

    if max_round is not None:
        from_end = int(max_round) - round_number
        if 0 <= from_end < len(names_from_end):
            return names_from_end[from_end]
    return f"{early_prefix} {round_number}"


def max_rounds_by_tree(slots: dict[str, BracketSlotDef] | list[BracketSlotDef]) -> dict[str, int]:
    """Highest round number present in each bracket tree."""
    totals: dict[str, int] = {}
    values = slots.values() if isinstance(slots, dict) else slots
    for slot in values:
        tree = slot.tree
        totals[tree] = max(totals.get(tree, 1), int(slot.round))
    return totals
