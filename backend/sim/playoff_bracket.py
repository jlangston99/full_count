# =============================================================================
# FILE GUIDE — backend/sim/playoff_bracket.py
# =============================================================================
# What this file does:
#   Builds *who plays whom* in tournament and playoff brackets — first-round
#   matchups, play-in games, cross-pool seeding, and random seed shuffles.
#
# In plain English:
#   Once teams are seeded 1, 2, 3, … this file pairs them the way real
#   tournaments do: 1 vs 8, 2 vs 7, or with play-in rounds where top seeds
#   get byes. It does not simulate games; it only decides pairings.
# =============================================================================

from __future__ import annotations

import itertools
import random

from backend.models import Team, TournamentEntry


# -----------------------------------------------------------------------------
# Division-aware pairing helpers
# -----------------------------------------------------------------------------


def _same_division(team_a: Team | None, team_b: Team | None) -> bool:
    """Return True when both teams share the same division (if known)."""
    if team_a is None or team_b is None:
        return False
    if team_a.division_id is None or team_b.division_id is None:
        return False
    return team_a.division_id == team_b.division_id


def divisional_pairing_mode(config: dict | None) -> str | None:
    """Return 'avoid', 'encourage', or None from stage/playoff config flags."""
    config = config or {}
    if config.get("avoid_divisional_matchups"):
        return "avoid"
    if config.get("encourage_divisional_matchups"):
        return "encourage"
    return None


def _select_divisional_opponent(home: Team, remaining: list[Team], mode: str) -> Team:
    """Pick from remaining bottom-half teams: prefer constraint, else lowest seed.

    Remaining is seed-ordered best-to-worst, so the last item is the lowest seed.
    """
    if mode == "avoid":
        preferred = [team for team in remaining if not _same_division(home, team)]
    elif mode == "encourage":
        preferred = [team for team in remaining if _same_division(home, team)]
    else:
        preferred = []
    pool = preferred if preferred else remaining
    return pool[-1]


def division_aware_bracket_pairings(
    teams: list[Team],
    *,
    mode: str | None = None,
) -> list[tuple[Team, Team]]:
    """Pair top-half seeds vs bottom-half, walking 1…n/2.

    Each unmatched higher seed looks at remaining bottom-half opponents:
    - avoid: take the lowest seed that is *not* the same division
    - encourage: take the lowest seed that *is* the same division
    - if no opponent satisfies the preference, take the lowest remaining seed
    """
    ordered = teams[:]
    if len(ordered) % 2 == 1:
        ordered = ordered[:-1]
    if len(ordered) < 2:
        return []
    if not mode:
        return standard_bracket_pairings(ordered)

    half = len(ordered) // 2
    top = ordered[:half]
    remaining = ordered[half:]
    pairings: list[tuple[Team, Team]] = []
    for home in top:
        opponent = _select_divisional_opponent(home, remaining, mode)
        remaining.remove(opponent)
        pairings.append((home, opponent))
    return pairings


# -----------------------------------------------------------------------------
# Round-one and standard bracket pairings
# -----------------------------------------------------------------------------


def round_one_matchups(
    entries: list[TournamentEntry],
    teams_by_id: dict[int, Team],
    *,
    avoid_divisional_matchups: bool = False,
    encourage_divisional_matchups: bool = False,
) -> list[tuple[Team, Team]]:
    """Build round-one pairings: higher seed listed first (home-field perspective)."""
    ordered = sorted(entries, key=lambda entry: entry.seed or 999)
    seeded_teams = [teams_by_id.get(entry.team_id) for entry in ordered]
    seeded_teams = [team for team in seeded_teams if team is not None]
    mode = None
    if avoid_divisional_matchups:
        mode = "avoid"
    elif encourage_divisional_matchups:
        mode = "encourage"
    return division_aware_bracket_pairings(seeded_teams, mode=mode)


def standard_bracket_pairings(teams: list[Team]) -> list[tuple[Team, Team]]:
    """Pair 1 vs N, 2 vs N-1, … for a standard single-elimination bracket.

    Slot order walks seeds sequentially (1vN, 2vN-1, …). Prefer
    ``locked_bracket_pairings`` for non-reseed R1 so adjacent-slot fixed-tree
    advancement keeps seed 1 opposite seed 2.
    """
    ordered = teams[:]
    if len(ordered) % 2 == 1:
        ordered = ordered[:-1]
    pairings: list[tuple[Team, Team]] = []
    for index in range(len(ordered) // 2):
        pairings.append((ordered[index], ordered[-(index + 1)]))
    return pairings


def ncaa_bracket_seed_order(size: int) -> list[int]:
    """1-based seed positions for an NCAA-style locked bracket (power-of-two).

    Recursively places each seed opposite its mirror so 1 and 2 sit in opposite
    halves (and 1/4, 2/3 in opposite quarters, etc.). Examples::

        4  → [1, 4, 2, 3]
        8  → [1, 8, 4, 5, 2, 7, 3, 6]
        16 → [1, 16, 8, 9, 4, 13, 5, 12, 2, 15, 7, 10, 3, 14, 6, 11]
    """
    if size <= 0:
        return []
    if size == 1:
        return [1]
    # Grow from [1, 2] by doubling; pad non-power-of-two by truncating the full tree.
    power = 1
    while power < size:
        power *= 2
    seeds = [1, 2]
    while len(seeds) < power:
        mirrored: list[int] = []
        bracket_size = len(seeds) * 2
        for seed in seeds:
            mirrored.append(seed)
            mirrored.append(bracket_size + 1 - seed)
        seeds = mirrored
    return [seed for seed in seeds if seed <= size]


def locked_bracket_pairings(teams: list[Team]) -> list[tuple[Team, Team]]:
    """Pair seed-ordered teams in NCAA locked-bracket slot order.

    Same 1-vs-(N+1-i) matchup *set* as ``standard_bracket_pairings``, but slots
    are ordered so adjacent fixed-tree winners keep top seeds in opposite halves
    (favorites meet only in the final on a power-of-two field).
    """
    ordered = teams[:]
    if len(ordered) % 2 == 1:
        ordered = ordered[:-1]
    count = len(ordered)
    if count < 2:
        return []
    positions = ncaa_bracket_seed_order(count)
    if len(positions) != count:
        # Non-power-of-two oddities: fall back to classic 1vN slot order.
        return standard_bracket_pairings(ordered)
    slot_teams = [ordered[seed - 1] for seed in positions]
    pairings: list[tuple[Team, Team]] = []
    for index in range(0, count, 2):
        pairings.append((slot_teams[index], slot_teams[index + 1]))
    return pairings


def bracket_slot_sort_key(slot_key: str) -> tuple[int, str, int]:
    """Sort key so M2 precedes M10 (and independent B{n}- prefixes stay grouped).

    Classic SE slots look like ``R1-M12``; multi-elim uses ``W-R1-M12`` or
    ``B3-W-R1-M12``. Lexicographic string sort breaks fixed-path advancement on
    brackets with 10+ matchups in a round (e.g. Olympics 256 → 128 R1 slots).
    """
    body = str(slot_key or "")
    bracket_index = -1
    if body.startswith("B") and "-" in body:
        head, rest = body.split("-", 1)
        if head[1:].isdigit():
            bracket_index = int(head[1:])
            body = rest
    prefix, match_text = body.rsplit("-M", 1) if "-M" in body else (body, "0")
    try:
        match_index = int(match_text)
    except ValueError:
        match_index = 0
    return bracket_index, prefix, match_index


def fixed_tree_bracket_pairings(teams: list[Team]) -> list[tuple[Team, Team]]:
    """Pair adjacent survivors in bracket slot order (M1 vs M2, M3 vs M4, …).

    Used when reseed_each_round is off so later rounds stay in original lanes
    instead of re-pairing 1 vs lowest remaining seed among all survivors.
    Expects R1 to have been laid out with ``locked_bracket_pairings`` (NCAA
    geometry) so a favorites sweep yields 1vs4 / 2vs3 semis, not 1vs2.
    """
    ordered = teams[:]
    if len(ordered) % 2 == 1:
        ordered = ordered[:-1]
    pairings: list[tuple[Team, Team]] = []
    for index in range(0, len(ordered), 2):
        pairings.append((ordered[index], ordered[index + 1]))
    return pairings


# -----------------------------------------------------------------------------
# Cross-pool and play-in formats
# -----------------------------------------------------------------------------


def cross_pool_interweave_seed_map(
    selected_with_rank: list[tuple[TournamentEntry, int]],
    *,
    placement: str = "POOL_PARTNER",
    start_seed: int = 1,
) -> dict[int, int]:
    """Map pool finishes into bracket slots according to the selected placement."""
    group_ids = sorted({entry.group_id for entry, _ in selected_with_rank if entry.group_id is not None})
    if not group_ids or len(group_ids) & (len(group_ids) - 1):
        return {}

    by_group: dict[int, dict[int, TournamentEntry]] = {group_id: {} for group_id in group_ids}
    for entry, pool_rank in selected_with_rank:
        if entry.group_id is not None:
            by_group[entry.group_id][pool_rank] = entry

    if sum(len(entries) for entries in by_group.values()) != len(selected_with_rank):
        return {}
    pool_size = len(by_group[group_ids[0]])
    if pool_size == 0 or any(
        sorted(by_group[group_id]) != list(range(1, pool_size + 1))
        for group_id in group_ids
    ):
        return {}

    placement = str(placement or "POOL_PARTNER").upper()
    if placement not in {"SAME_POOL", "POOL_PARTNER", "POOL_AVOID"}:
        placement = "POOL_PARTNER"
    team_count = len(group_ids) * pool_size

    if placement == "SAME_POOL" and not _is_power_of_two(pool_size):
        return _same_pool_seed_map(by_group, group_ids, start_seed=start_seed)
    if not _is_power_of_two(team_count):
        return {}

    slot_order = ncaa_bracket_seed_order(team_count)
    seed_map: dict[int, int] = {}

    def seed_for_region(region_start: int, region_size: int, local_seed: int) -> int:
        local_order = ncaa_bracket_seed_order(region_size)
        local_slot = local_order.index(local_seed)
        return start_seed - 1 + slot_order[region_start + local_slot]

    if placement == "SAME_POOL":
        for group_index, group_id in enumerate(group_ids):
            region_start = group_index * pool_size
            for rank, entry in by_group[group_id].items():
                seed_map[entry.team_id] = seed_for_region(region_start, pool_size, rank)
        return seed_map

    if placement == "POOL_PARTNER":
        region_size = pool_size * 2
        for pair_index in range(0, len(group_ids), 2):
            first_group, second_group = group_ids[pair_index : pair_index + 2]
            region_start = pair_index * pool_size
            for rank in range(1, pool_size + 1):
                first_entry = by_group[first_group][rank]
                second_entry = by_group[second_group][rank]
                seed_map[first_entry.team_id] = seed_for_region(region_start, region_size, rank)
                seed_map[second_entry.team_id] = seed_for_region(
                    region_start, region_size, pool_size + rank
                )
        return seed_map

    # Keep the four-pool/top-four layout explicitly aligned with the approved matrix.
    if len(group_ids) == 4 and pool_size == 4:
        opening = [
            (0, 1), (2, 4), (3, 2), (1, 3),
            (1, 1), (3, 4), (2, 2), (0, 3),
            (2, 1), (0, 4), (1, 2), (3, 3),
            (3, 1), (1, 4), (0, 2), (2, 3),
        ]
        return {
            by_group[group_ids[group_index]][rank].team_id: start_seed - 1 + slot_order[slot]
            for slot, (group_index, rank) in enumerate(opening)
        }
    # Four pools, top eight: keep 1v8 / 4v5 / 2v7 / 3v6, and split the
    # partner halves so the first round is not A/D then B/C.
    if len(group_ids) == 4 and pool_size == 8:
        opening = [
            (0, 1), (3, 8), (1, 4), (2, 5),
            (3, 2), (0, 7), (2, 3), (1, 6),
            (3, 1), (0, 8), (2, 4), (1, 5),
            (0, 2), (3, 7), (1, 3), (2, 6),
            (1, 1), (2, 8), (0, 4), (3, 5),
            (2, 2), (1, 7), (3, 3), (0, 6),
            (2, 1), (1, 8), (3, 4), (0, 5),
            (1, 2), (2, 7), (0, 3), (3, 6),
        ]
        return {
            by_group[group_ids[group_index]][rank].team_id: start_seed - 1 + slot_order[slot]
            for slot, (group_index, rank) in enumerate(opening)
        }
    if len(group_ids) == 8 and pool_size == 4:
        opening = [
            (0, 1), (6, 4), (4, 2), (7, 3),
            (1, 1), (3, 4), (5, 2), (2, 3),
            (2, 1), (4, 4), (6, 2), (5, 3),
            (3, 1), (1, 4), (7, 2), (0, 3),
            (4, 1), (2, 4), (0, 2), (3, 3),
            (5, 1), (7, 4), (1, 2), (6, 3),
            (6, 1), (0, 4), (2, 2), (1, 3),
            (7, 1), (5, 4), (3, 2), (4, 3),
        ]
        return {
            by_group[group_ids[group_index]][rank].team_id: start_seed - 1 + slot_order[slot]
            for slot, (group_index, rank) in enumerate(opening)
        }

    # Other power-of-two pool counts still pair the best finisher with the worst:
    # rank 1 vs pool_size, rank 2 vs pool_size-1, and so on. Opponent pools are
    # rotated so same-pool clubs stay apart for as long as a higher-seed win allows.
    opening = _pool_avoid_opening(len(group_ids), pool_size)
    return {
        by_group[group_ids[group_index]][rank].team_id: start_seed - 1 + slot_order[slot]
        for slot, (group_index, rank) in enumerate(opening)
    }


def _is_power_of_two(value: int) -> bool:
    return value > 0 and value & (value - 1) == 0


def _pool_avoid_bands(pool_size: int) -> list[tuple[int, int]]:
    """First-round rank pairs: 1 vs n, 2 vs n-1, and a middle rank against itself."""
    bands = [(rank, pool_size + 1 - rank) for rank in range(1, pool_size // 2 + 1)]
    if pool_size % 2 == 1:
        middle = pool_size // 2 + 1
        bands.append((middle, middle))
    return bands


def _pool_avoid_opening_for_offsets(
    group_count: int,
    pool_size: int,
    offsets: tuple[int, ...],
) -> list[tuple[int, int]] | None:
    """Place complementary finishes into adjacent bracket slots."""
    opening: list[tuple[int, int]] = []
    for band_index, (better_rank, worse_rank) in enumerate(_pool_avoid_bands(pool_size)):
        rotation = offsets[band_index]
        if better_rank != worse_rank:
            for group_index in range(group_count):
                opening.append((group_index, better_rank))
                opening.append(((group_index + rotation) % group_count, worse_rank))
            continue
        used: set[int] = set()
        for group_index in range(group_count):
            if group_index in used:
                continue
            opponent = (group_index + rotation) % group_count
            if opponent == group_index or opponent in used:
                opponent = next(
                    (
                        candidate
                        for candidate in range(group_count)
                        if candidate != group_index and candidate not in used
                    ),
                    None,
                )
            if opponent is None:
                return None
            opening.append((group_index, better_rank))
            opening.append((opponent, better_rank))
            used.add(group_index)
            used.add(opponent)
    if len(opening) != group_count * pool_size or len(set(opening)) != len(opening):
        return None
    return opening


def _predicted_same_pool_round(opening: list[tuple[int, int]]) -> int:
    """Return the first round a same-pool meeting is predicted if the better finish wins.

    A result past the final means the bracket never forces a same-pool game.
    """
    winners: list[tuple[int, int]] = []
    for index in range(0, len(opening), 2):
        left, right = opening[index], opening[index + 1]
        if left[0] == right[0]:
            return 1
        winners.append(left if _better_pool_finish(left, right) else right)
    round_number = 2
    while len(winners) > 1:
        next_winners: list[tuple[int, int]] = []
        for index in range(0, len(winners), 2):
            left, right = winners[index], winners[index + 1]
            if left[0] == right[0]:
                return round_number
            next_winners.append(left if _better_pool_finish(left, right) else right)
        winners = next_winners
        round_number += 1
    return round_number


def _better_pool_finish(left: tuple[int, int], right: tuple[int, int]) -> bool:
    if left[1] != right[1]:
        return left[1] < right[1]
    return left[0] <= right[0]


def _pool_avoid_seed_orders(group_count: int, pool_size: int) -> list[tuple[int, ...]]:
    """Candidate pool orders for each finish band, strongest seed first."""
    identity = tuple(range(group_count))
    if group_count <= 4:
        return list(itertools.permutations(range(group_count)))
    rotations = [tuple((index + shift) % group_count for index in range(group_count)) for shift in range(group_count)]
    if identity not in rotations:
        rotations.insert(0, identity)
    return rotations


def _pool_avoid_opening_from_orders(
    group_count: int,
    pool_size: int,
    orders: list[tuple[int, ...]],
) -> list[tuple[int, int]] | None:
    """Place each finish band on its NCAA seed line, then walk the locked tree."""
    team_count = group_count * pool_size
    seed_team: dict[int, tuple[int, int]] = {}
    for rank, pools in enumerate(orders, start=1):
        if len(pools) != group_count or len(set(pools)) != group_count:
            return None
        for index, pool in enumerate(pools):
            seed_team[(rank - 1) * group_count + index + 1] = (pool, rank)
    if len(seed_team) != team_count:
        return None
    opening = [seed_team[seed] for seed in ncaa_bracket_seed_order(team_count)]
    if len(opening) != team_count or len(set(opening)) != team_count:
        return None
    return opening


def _pool_avoid_opening(group_count: int, pool_size: int) -> list[tuple[int, int]]:
    """Spread high-vs-low first-round games through the bracket and delay same-pool meetings."""
    if group_count == 1:
        orders = [(0,)] * pool_size
        opening = _pool_avoid_opening_from_orders(group_count, pool_size, orders)
        if opening is None:
            raise ValueError("POOL_AVOID could not place every pool finisher")
        return opening

    candidates = _pool_avoid_seed_orders(group_count, pool_size)
    best_opening: list[tuple[int, int]] | None = None
    best_score = -1
    best_orders: tuple[tuple[int, ...], ...] | None = None

    def consider(orders: list[tuple[int, ...]]) -> None:
        nonlocal best_opening, best_score, best_orders
        opening = _pool_avoid_opening_from_orders(group_count, pool_size, orders)
        if opening is None:
            return
        score = _predicted_same_pool_round(opening)
        order_key = tuple(orders)
        if score > best_score or (score == best_score and (best_orders is None or order_key < best_orders)):
            best_opening = opening
            best_score = score
            best_orders = order_key

    if group_count <= 4:
        def search(rank: int, orders: list[tuple[int, ...]]) -> None:
            if rank > pool_size:
                consider(orders)
                return
            for pools in candidates:
                orders.append(pools)
                opening = _pool_avoid_opening_from_orders(
                    group_count,
                    pool_size,
                    orders + [tuple(range(group_count))] * (pool_size - rank),
                )
                # Reject a finished first-round pair that already shares a pool.
                clash = False
                if opening is not None:
                    seed_team = {}
                    for filled_rank, filled in enumerate(orders, start=1):
                        for index, pool in enumerate(filled):
                            seed_team[(filled_rank - 1) * group_count + index + 1] = pool
                    for index in range(0, len(opening), 2):
                        left_seed = ncaa_bracket_seed_order(group_count * pool_size)[index]
                        right_seed = ncaa_bracket_seed_order(group_count * pool_size)[index + 1]
                        if left_seed in seed_team and right_seed in seed_team and seed_team[left_seed] == seed_team[right_seed]:
                            clash = True
                            break
                if not clash:
                    search(rank + 1, orders)
                orders.pop()
                if best_score >= _predicted_round_count(group_count * pool_size) + 1:
                    return

        search(1, [])
    else:
        # Large fields: keep the search to one shared pool order per finish band.
        for pools in candidates:
            consider([pools] * pool_size)
        if best_opening is None:
            for shift in range(group_count):
                orders = [
                    tuple((index + shift + rank) % group_count for index in range(group_count))
                    for rank in range(pool_size)
                ]
                consider(orders)

    if best_opening is None:
        raise ValueError("POOL_AVOID could not place every pool finisher")
    return best_opening


def _predicted_round_count(team_count: int) -> int:
    rounds = 0
    remaining = team_count
    while remaining > 1:
        remaining //= 2
        rounds += 1
    return rounds


def _same_pool_seed_map(
    by_group: dict[int, dict[int, TournamentEntry]],
    group_ids: list[int],
    *,
    start_seed: int,
) -> dict[int, int]:
    """Give each pool's top finishers byes, then pair its remaining teams."""
    pool_size = len(by_group[group_ids[0]])
    padded_pool_size = 1
    while padded_pool_size < pool_size:
        padded_pool_size *= 2
    byes_per_pool = padded_pool_size - pool_size
    bye_count = byes_per_pool * len(group_ids)
    team_count = pool_size * len(group_ids)
    seed_map: dict[int, int] = {}

    next_seed = start_seed
    for rank in range(1, byes_per_pool + 1):
        for group_id in group_ids:
            seed_map[by_group[group_id][rank].team_id] = next_seed
            next_seed += 1

    remaining_by_group = {
        group_id: list(range(byes_per_pool + 1, pool_size + 1))
        for group_id in group_ids
    }
    pair_specs: list[tuple[int, int, int]] = []
    for group_id in group_ids:
        ranks = remaining_by_group[group_id]
        for index in range(len(ranks) // 2):
            pair_specs.append((group_id, ranks[index], ranks[-(index + 1)]))

    first_seed = start_seed + bye_count
    last_seed = start_seed + team_count - 1
    for index, (group_id, better_rank, lower_rank) in enumerate(pair_specs):
        seed_map[by_group[group_id][better_rank].team_id] = first_seed + index
        seed_map[by_group[group_id][lower_rank].team_id] = last_seed - index
    return seed_map


def cross_group_play_in_pairings(
    entries: list[TournamentEntry],
    teams_by_id: dict[int, Team],
    *,
    middle_ranks: list[int],
    bottom_ranks: list[int],
    pool_groups: dict[int, str] | None = None,
) -> list[tuple[Team, Team]]:
    """Pair middle-tier hosts vs mirrored bottom-tier opponents from the other pool.

    Example with middle 5-8 and bottom 9-12: A5 hosts B12, A6 hosts B11, …, and
    B5 hosts A12, B6 hosts A11, … (eight one-game matchups, sixteen teams total).

    Africa Cup style (middle 1-4, bottom 5-8): A1 hosts B8, A2 hosts B7, …, and
    B1 hosts A8, B2 hosts A7, … .

    Prefer entry.group_id when present; otherwise use pool_groups team_id → "A"/"B"
    from stage config (written at advancement time).
    """
    by_group: dict[int | str, dict[int, TournamentEntry]] = {}
    for entry in entries:
        group_key: int | str | None = entry.group_id
        if group_key is None and pool_groups:
            letter = pool_groups.get(entry.team_id)
            if letter:
                group_key = str(letter).upper()
        if group_key is None:
            continue
        pool_rank = entry.seed or 0
        by_group.setdefault(group_key, {})[pool_rank] = entry

    group_ids = sorted(by_group)
    if len(group_ids) != 2:
        ordered = sorted(entries, key=lambda item: item.seed or 999)
        teams = [teams_by_id[entry.team_id] for entry in ordered if entry.team_id in teams_by_id]
        return standard_bracket_pairings(teams)

    first_group, second_group = group_ids[0], group_ids[1]
    pairings: list[tuple[Team, Team]] = []
    for middle_rank, bottom_rank in zip(middle_ranks, reversed(bottom_ranks)):
        first_entry = by_group[first_group].get(middle_rank)
        second_bottom = by_group[second_group].get(bottom_rank)
        if first_entry is not None and second_bottom is not None:
            host = teams_by_id.get(first_entry.team_id)
            guest = teams_by_id.get(second_bottom.team_id)
            if host is not None and guest is not None:
                pairings.append((host, guest))

        second_entry = by_group[second_group].get(middle_rank)
        first_bottom = by_group[first_group].get(bottom_rank)
        if second_entry is not None and first_bottom is not None:
            host = teams_by_id.get(second_entry.team_id)
            guest = teams_by_id.get(first_bottom.team_id)
            if host is not None and guest is not None:
                pairings.append((host, guest))
    return pairings


def play_in_first_round_pairings(
    entries: list[TournamentEntry],
    teams_by_id: dict[int, Team],
    *,
    play_in_byes: int,
    mode: str | None = None,
) -> list[tuple[Team, Team]]:
    """Pair only the non-bye seeds (e.g. 5v12, 6v11, 7v10, 8v9 when play_in_byes=4)."""
    play_in_entries = sorted(
        (entry for entry in entries if (entry.seed or 0) > play_in_byes),
        key=lambda entry: entry.seed or 999,
    )
    play_in_teams = [teams_by_id[entry.team_id] for entry in play_in_entries if entry.team_id in teams_by_id]
    return division_aware_bracket_pairings(play_in_teams, mode=mode)


def play_in_quarterfinal_pairings(
    bye_teams: list[Team],
    play_in_winners: list[Team],
) -> list[tuple[Team, Team]]:
    """Pair each bye seed with the matching play-in winner (1 vs 5–12 winner, 2 vs 6–11, …)."""
    pairings: list[tuple[Team, Team]] = []
    for index, bye_team in enumerate(bye_teams):
        if index < len(play_in_winners):
            pairings.append((bye_team, play_in_winners[index]))
    return pairings


# -----------------------------------------------------------------------------
# Random draw
# -----------------------------------------------------------------------------


def shuffle_entry_seeds(
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
) -> None:
    """Randomize bracket seed numbers for a fixed entry set (e.g. AMRC round-one draw)."""
    shuffled = entries[:]
    rng.shuffle(shuffled)
    for seed, entry in enumerate(shuffled, start=1):
        entry.seed = seed
