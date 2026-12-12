"""
================================================================================
FILE GUIDE — bracket_seeding.py
================================================================================

WHAT THIS FILE DOES
-------------------
Assigns bracket seeds when teams advance from one tournament stage to another
(for example, group stage → knockout bracket). It also orders teams between
bracket rounds when "reseed each round" is enabled.

HOW IT WORKS (HIGH LEVEL)
-------------------------
1. Read seeding settings from the stage config (with legacy key fallbacks).
2. When teams advance, build a team_id → seed map using the chosen "initial"
   mode: pool finish, national Elo, league standing, random, interweave, etc.
3. Store pool-finish ranks on the config for later reseeding.
4. Before each bracket round (if reseeding is on), sort remaining teams by the
   configured reseed metric.

INITIAL SEEDING MODES (examples)
---------------------------------
- last_round — default: pool rank bands, optional shuffle within each band.
- national_ranking / league_standing — strength or season record order.
- random — shuffled seeds.
- interweave — cross-pool A1/B1/A2/B2 style via playoff_bracket helper.
- pool_rank — keep each team's pool finish as seed (1–N per group; for dual-pool
  reverse pairings like Euro play-in / Africa Cup).
- split_bracket — winners and losers brackets get separate seed ranges.
- preserve_entry_seeds — keep entry.seed values from the prior stage.

MAIN ENTRY POINTS
-----------------
- parse_bracket_seeding_config — normalize config dict to BracketSeedingConfig.
- assign_bracket_seeds_from_advances — team_id → seed when entering a bracket.
- order_teams_for_reseed — sort survivors before the next bracket round.
================================================================================
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Game, Team, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.nation_ratings import nation_id_for_team, rating_lookup
from backend.sim.playoff_bracket import cross_pool_interweave_seed_map
from backend.sim.tiebreakers import sort_teams_by_record


# =============================================================================
# CONSTANTS
# =============================================================================

# Allowed values for config["seeding"]["initial"] after parsing.
INITIAL_MODES = frozenset(
    {
        "last_round",
        "national_ranking",
        "club_power",
        "league_standing",
        "random",
        "interweave",
        "pool_rank",
        "split_bracket",
        "preserve_entry_seeds",
    }
)

# Allowed values for config["seeding"]["reseed_metric"].
RESEED_METRICS = frozenset(
    {
        "entry_seed",
        "national_ranking",
        "club_power",
        "league_standing",
        "pool_finish",
        "random",
    }
)


# =============================================================================
# CONFIGURATION
# =============================================================================


@dataclass(frozen=True)
class BracketSeedingConfig:
    """
    Normalized bracket seeding options from a tournament stage config dict.

    Attributes:
        initial: How to assign seeds when teams first enter the bracket stage.
        shuffle_within_band: When True, teams with the same pool finish may be
            shuffled before seed numbers are assigned (last_round / split paths).
        reseed_each_round: Whether to re-order teams before each bracket round.
        reseed_metric: Criterion for between-round ordering (entry_seed, Elo, etc.).
    """

    initial: str
    shuffle_within_band: bool
    order_band_by_stage_record: bool
    reseed_each_round: bool
    reseed_metric: str
    pool_placement: str = "POOL_PARTNER"


def parse_bracket_seeding_config(config: dict | None) -> BracketSeedingConfig:
    """
    Parse raw stage config into a BracketSeedingConfig with legacy fallbacks.

    Legacy top-level keys (entry_by_finish, cross_pool_seeding, random_first_round)
    are mapped to initial modes when seeding.initial is absent.

    Unknown reseed_metric values fall back to "entry_seed".
    """
    config = config or {}
    seeding = dict(config.get("seeding") or {})

    initial = seeding.get("initial")
    if not initial:
        # Plain: older configs used separate flags instead of seeding.initial.
        if config.get("entry_by_finish"):
            initial = "split_bracket"
        elif config.get("cross_pool_seeding") == "interweave":
            initial = "interweave"
        elif config.get("random_first_round"):
            initial = "random"
        else:
            initial = "last_round"

    reseed_each_round = bool(seeding.get("reseed_each_round", True))
    reseed_metric = seeding.get("reseed_metric") or "entry_seed"
    if reseed_metric not in RESEED_METRICS:
        reseed_metric = "entry_seed"
    pool_placement = str(seeding.get("pool_placement") or "POOL_PARTNER").upper()
    if pool_placement not in {"SAME_POOL", "POOL_PARTNER", "POOL_AVOID"}:
        pool_placement = "POOL_PARTNER"

    return BracketSeedingConfig(
        initial=initial,
        shuffle_within_band=bool(seeding.get("shuffle_within_band", True)),
        order_band_by_stage_record=bool(seeding.get("order_band_by_stage_record", False)),
        reseed_each_round=reseed_each_round,
        reseed_metric=reseed_metric,
        pool_placement=pool_placement,
    )


def record_pool_ranks_in_config(
    config: dict,
    selected_with_rank: list[tuple[TournamentEntry, int]],
) -> None:
    """
    Persist each advancing team's pool finish rank on the stage config.

    Writes config["entry_pool_ranks"] as team_id (str) → pool_rank (int).
    Used later when reseed_metric is "pool_finish".
    """
    ranks = dict(config.get("entry_pool_ranks") or {})
    for entry, pool_rank in selected_with_rank:
        ranks[str(entry.team_id)] = pool_rank
    config["entry_pool_ranks"] = ranks


def group_letter_from_name(name: str | None) -> str | None:
    """Extract a single pool letter from a group name like 'Group A' or 'A'."""
    if not name:
        return None
    cleaned = str(name).strip()
    if not cleaned:
        return None
    if len(cleaned) == 1 and cleaned.isalpha():
        return cleaned.upper()
    # Prefer the last standalone letter token ("Group A" → A).
    for token in reversed(cleaned.replace("-", " ").split()):
        if len(token) == 1 and token.isalpha():
            return token.upper()
    return None


def record_pool_groups_in_config(
    db: Session,
    config: dict,
    selected_with_rank: list[tuple[TournamentEntry, int]],
) -> None:
    """
    Persist each advancing team's source pool letter on the stage config.

    Writes config["entry_pool_groups"] as team_id (str) → "A" / "B" / ….
    Used for dual-pool reverse pairings and 1a/8b seed labels.
    """
    groups = dict(config.get("entry_pool_groups") or {})
    for entry, _pool_rank in selected_with_rank:
        group_id = getattr(entry, "group_id", None)
        if group_id is None:
            continue
        group = db.get(TournamentGroup, group_id)
        letter = group_letter_from_name(group.name if group is not None else None)
        if letter:
            groups[str(entry.team_id)] = letter
    if groups:
        config["entry_pool_groups"] = groups


def uses_pool_seed_labels(config: dict | None) -> bool:
    """True when seeds came from pool finishes and should show group-place labels."""
    config = config or {}
    if config.get("pairing") == "cross_group_play_in":
        return True
    initial = (config.get("seeding") or {}).get("initial")
    if not initial:
        # Legacy dual-pool configs may omit seeding.initial.
        initial = parse_bracket_seeding_config(config).initial
    return initial in {"last_round", "interweave", "pool_rank"}


def format_pool_seed_label(
    seed: int | None,
    team_id: int | None,
    config: dict | None,
) -> str | None:
    """Return a pool-finish label like 'A1' when pool-finish seeds are in use."""
    if seed is None or team_id is None:
        return None
    config = config or {}
    if not uses_pool_seed_labels(config):
        return None
    letter = config.get("entry_pool_groups", {}).get(str(team_id))
    if not letter:
        return None
    # Prefer recorded pool finish when present (matches A1/B3 meaning).
    ranks = config.get("entry_pool_ranks") or {}
    rank = ranks.get(str(team_id))
    number = rank if rank is not None else seed
    return f"{str(letter).upper()}{number}"


# =============================================================================
# SORTING HELPERS
# =============================================================================


def _rng_for_stage(from_stage: TournamentStage, to_stage: TournamentStage) -> random.Random:
    """
    Deterministic RNG for seed assignment between two stages.

    Same tournament + target stage always yields the same shuffle when needed.
    """
    return random.Random(from_stage.tournament_id * 100 + to_stage.id)


def _sort_entries_by_national_ranking(
    db: Session,
    entries: list[TournamentEntry],
    *,
    lookup: dict[int, dict[str, float | int]] | None = None,
) -> list[TournamentEntry]:
    """
    Sort entries by nation Elo rating (highest first), then team name.

    Prefers each entry's locked phase-start elo_rating when present so mid-event
    live Nation Elo cannot reshuffle bracket order. Loads Team by team_id
    (TournamentEntry has no team relationship).
    """
    from backend.models import Team

    ratings = lookup if lookup is not None else rating_lookup(db)

    def sort_key(entry: TournamentEntry) -> tuple[float, str]:
        """One entry's sort key: negative Elo (higher rating first), then name."""
        team = db.get(Team, entry.team_id) if entry.team_id is not None else None
        name = team.name if team is not None else str(entry.team_id)
        if entry.elo_rating is not None:
            return (-float(entry.elo_rating), name)

        nation_id = nation_id_for_team(db, team) if team is not None else None
        rating = ratings.get(nation_id, {}).get("elo_rating", 0) if nation_id is not None else 0
        return (-float(rating), name)

    return sorted(entries, key=sort_key)




def _sort_entries_by_club_power(
    db: Session,
    entries: list[TournamentEntry],
) -> list[TournamentEntry]:
    """Sort club entries by club power Elo (highest first); seeding hint for club events."""
    from backend.club_power_ratings import rating_lookup
    from backend.models import Team

    lookup = rating_lookup(db)

    def sort_key(entry: TournamentEntry):
        team = db.get(Team, entry.team_id)
        name = team.name if team is not None else ""
        power = lookup.get(entry.team_id, {}).get("power_rating", 0) if entry.team_id else 0
        return (-float(power), name)

    return sorted(entries, key=sort_key)

def _sort_entries_by_league_standing(
    db: Session,
    entries: list[TournamentEntry],
) -> list[TournamentEntry]:
    """
    Sort entries by regular-season league record (best record first).

    Prefers game-derived W-L for the tournament season so playoff results on
    Team.wins cannot reshuffle seeds.
    """
    from backend.models import Team, Tournament
    from backend.team_records import apply_team_records, build_team_record_lookup

    teams: list[Team] = []
    for entry in entries:
        team = db.get(Team, entry.team_id)
        if team is not None:
            teams.append(team)
    if not teams:
        return list(entries)

    season = None
    stage = db.get(TournamentStage, entries[0].stage_id) if entries else None
    if stage is not None:
        tournament = db.get(Tournament, stage.tournament_id)
        if tournament is not None:
            season = tournament.season
    league_ids = {team.league_id for team in teams if team.league_id is not None}
    if season is not None and len(league_ids) == 1:
        league_id = next(iter(league_ids))
        lookup = build_team_record_lookup(
            db,
            season=season,
            league_id=league_id,
            team_ids={team.id for team in teams},
        )
        if any(lookup.get(team.id, (0, 0)) != (0, 0) for team in teams):
            apply_team_records(teams, lookup)

    team_order = {team.id: index for index, team in enumerate(sort_teams_by_record(teams), start=1)}
    return sorted(entries, key=lambda entry: team_order.get(entry.team_id, 999))


def apply_initial_seeds_to_stage_entries(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    config: dict | None = None,
) -> list[TournamentEntry]:
    """
    Assign entry.seed for a first bracket round according to seeding.initial.

    League playoffs declare initial=league_standing so the best regular-season
    record among qualifiers is seed 1 (e.g. Rome in ESL). Without this step,
    raw assemble order / stale seeds are used for pairings.
    """
    if not entries:
        return entries
    config = config if config is not None else (stage.config or {})
    seeding = parse_bracket_seeding_config(config)
    if seeding.initial == "preserve_entry_seeds":
        return sorted(entries, key=lambda entry: entry.seed or 999)
    if seeding.initial == "league_standing":
        ordered = _sort_entries_by_league_standing(db, entries)
    elif seeding.initial == "national_ranking":
        ordered = _sort_entries_by_national_ranking(db, entries)
    elif seeding.initial == "club_power":
        ordered = _sort_entries_by_club_power(db, entries)
    elif seeding.initial == "random":
        ordered = list(entries)
        _rng_for_stage(stage, stage).shuffle(ordered)
    else:
        return sorted(entries, key=lambda entry: entry.seed or 999)

    for seed, entry in enumerate(ordered, start=1):
        entry.seed = seed
    db.flush()
    return ordered


# =============================================================================
# INITIAL BRACKET SEED ASSIGNMENT
# =============================================================================


def assign_bracket_seeds_from_advances(
    db: Session,
    *,
    from_stage: TournamentStage,
    to_stage: TournamentStage,
    selected_with_rank: list[tuple[TournamentEntry, int]],
    config: dict,
    start_seed: int = 1,
) -> dict[int, int]:
    """
    Return team_id → bracket seed for teams advancing into a bracket stage.

    Args:
        selected_with_rank: (entry, pool_rank) pairs for teams that advanced.
            pool_rank is finish position within their pool (1 = best).
        start_seed: First seed number to assign (usually 1).
        config: Mutable stage config; pool ranks are recorded on it.

    Returns:
        Dict mapping each advancing team's team_id to its bracket seed integer.
    """
    seeding = parse_bracket_seeding_config(config)
    rng = _rng_for_stage(from_stage, to_stage)
    record_pool_ranks_in_config(config, selected_with_rank)
    # Pool finish and legacy band seeding need source-group labels.
    if uses_pool_seed_labels(config):
        record_pool_groups_in_config(db, config, selected_with_rank)

    if seeding.initial == "random":
        entries = [entry for entry, _ in selected_with_rank]
        shuffled = entries[:]
        rng.shuffle(shuffled)
        return {entry.team_id: index for index, entry in enumerate(shuffled, start=start_seed)}

    if seeding.initial in {"interweave", "pool_rank"}:
        if seeding.initial == "pool_rank" and config.get("pairing") == "cross_group_play_in":
            return {entry.team_id: pool_rank for entry, pool_rank in selected_with_rank}
        seed_map = cross_pool_interweave_seed_map(
            selected_with_rank,
            placement=seeding.pool_placement,
            start_seed=start_seed,
        )
        if seed_map:
            if seeding.pool_placement == "SAME_POOL":
                group_count = len(
                    {entry.group_id for entry, _ in selected_with_rank if entry.group_id is not None}
                )
                pool_size = max(
                    (
                        sum(1 for candidate, _ in selected_with_rank if candidate.group_id == group_id)
                        for group_id in {entry.group_id for entry, _ in selected_with_rank if entry.group_id is not None}
                    ),
                    default=0,
                )
                padded_pool_size = 1
                while padded_pool_size < pool_size:
                    padded_pool_size *= 2
                required_byes = group_count * (padded_pool_size - pool_size)
                if required_byes:
                    config["play_in_byes"] = required_byes
            return seed_map
        if seeding.initial == "pool_rank":
            # Keep legacy pool_rank configs operational when source-group IDs
            # were not retained and there is no placement map to reconstruct.
            return {entry.team_id: pool_rank for entry, pool_rank in selected_with_rank}

    if seeding.initial == "split_bracket" or config.get("entry_by_finish"):
        return _split_bracket_seed_map(
            db,
            selected_with_rank,
            config,
            start_seed=start_seed,
            rng=rng,
            seeding=seeding,
        )

    if seeding.initial == "national_ranking":
        entries = [entry for entry, _ in selected_with_rank]
        ordered = _sort_entries_by_national_ranking(db, entries)
        return {entry.team_id: index for index, entry in enumerate(ordered, start=start_seed)}

    if seeding.initial == "league_standing":
        entries = [entry for entry, _ in selected_with_rank]
        ordered = _sort_entries_by_league_standing(db, entries)
        return {entry.team_id: index for index, entry in enumerate(ordered, start=start_seed)}

    if seeding.initial == "club_power":
        entries = [entry for entry, _ in selected_with_rank]
        ordered = _sort_entries_by_club_power(db, entries)
        return {entry.team_id: index for index, entry in enumerate(ordered, start=start_seed)}

    if seeding.initial == "preserve_entry_seeds":
        return {
            entry.team_id: entry.seed or (start_seed + index)
            for index, (entry, _) in enumerate(selected_with_rank)
        }

    if seeding.initial == "by_source_group":
        return _by_source_group_seed_map(selected_with_rank, start_seed=start_seed)

    return _last_round_seed_map(
        db,
        from_stage,
        to_stage,
        selected_with_rank,
        start_seed=start_seed,
        rng=rng,
        shuffle_within_band=seeding.shuffle_within_band,
        order_band_by_stage_record=seeding.order_band_by_stage_record,
    )


def _by_source_group_seed_map(
    selected_with_rank: list[tuple[TournamentEntry, int]],
    *,
    start_seed: int = 1,
) -> dict[int, int]:
    """Assign consecutive seeds per source pool so each group fills one mini-bracket.

    Groups are ordered by group_id; within a group, better pool_rank gets the
    lower local seed. Combined with contiguous opening-seed maps, Group A
    becomes B0 seeds 1–K, Group B becomes B1, and so on.
    """
    by_group: dict[int | None, list[tuple[TournamentEntry, int]]] = defaultdict(list)
    for entry, pool_rank in selected_with_rank:
        by_group[entry.group_id].append((entry, pool_rank))

    seed_map: dict[int, int] = {}
    next_seed = max(1, start_seed)
    # None-keyed leftovers last so authored groups keep contiguous blocks.
    ordered_keys = sorted((key for key in by_group if key is not None), key=lambda value: int(value))
    if None in by_group:
        ordered_keys.append(None)
    for group_key in ordered_keys:
        band = sorted(by_group[group_key], key=lambda item: (item[1], item[0].id or 0))
        for entry, _pool_rank in band:
            seed_map[entry.team_id] = next_seed
            next_seed += 1
    return seed_map


def _last_round_seed_map(
    db: Session,
    from_stage: TournamentStage,
    to_stage: TournamentStage,
    selected_with_rank: list[tuple[TournamentEntry, int]],
    *,
    start_seed: int,
    rng: random.Random,
    shuffle_within_band: bool,
    order_band_by_stage_record: bool,
) -> dict[int, int]:
    """
    Default seeding: better pool finish → lower (better) seed number.

    Teams with the same pool_rank form a band; optional shuffle within band,
    then seeds assigned sequentially in pool_rank order.
    """
    bands: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry, pool_rank in selected_with_rank:
        bands[pool_rank].append(entry)

    records = (
        _stage_record_metrics(db, from_stage.id, {entry.team_id for entry, _ in selected_with_rank})
        if order_band_by_stage_record
        else {}
    )
    seed_map: dict[int, int] = {}
    next_seed = max(1, start_seed)
    # Plain: pool_rank 1 gets seeds before pool_rank 2, etc.
    for pool_rank in sorted(bands):
        band = bands[pool_rank][:]
        if order_band_by_stage_record:
            # Shuffle first so stable sorting leaves only exact record/run-diff
            # ties random while preserving record and run-differential priority.
            rng.shuffle(band)
            band.sort(
                key=lambda entry: (
                    -records[entry.team_id][0],
                    records[entry.team_id][1],
                    -records[entry.team_id][2],
                )
            )
        elif shuffle_within_band:
            rng.shuffle(band)
        for entry in band:
            seed_map[entry.team_id] = next_seed
            next_seed += 1
    return seed_map


def _stage_record_metrics(
    db: Session,
    stage_id: int,
    team_ids: set[int],
) -> dict[int, tuple[int, int, int]]:
    """Return stage-only (wins, losses, run differential) for selected teams."""
    metrics = {team_id: [0, 0, 0] for team_id in team_ids}
    tournament_games = db.scalars(
        select(TournamentGame).where(TournamentGame.stage_id == stage_id)
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final" or game.game_type == "tiebreaker":
            continue
        if game.home_team_id not in team_ids and game.away_team_id not in team_ids:
            continue

        home = metrics.get(game.home_team_id)
        away = metrics.get(game.away_team_id)
        if home is not None:
            home[2] += game.home_score - game.away_score
            home[0 if game.home_score > game.away_score else 1] += 1
        if away is not None:
            away[2] += game.away_score - game.home_score
            away[0 if game.away_score > game.home_score else 1] += 1
    return {
        team_id: (values[0], values[1], values[2])
        for team_id, values in metrics.items()
    }


def _split_bracket_seed_map(
    db: Session,
    selected_with_rank: list[tuple[TournamentEntry, int]],
    config: dict,
    *,
    start_seed: int,
    rng: random.Random,
    seeding: BracketSeedingConfig,
) -> dict[int, int]:
    """
    Seed winners / middle / losers bands into separate numeric ranges.

    entry_by_finish maps pool_rank → "winners", "middle" (TE L1), or "losers"
    (DE L / TE L2). Winners get seeds starting at start_seed; middle starts at
    winners_seeds + 1; losers start after the middle band.
    """
    entry_by_finish = {int(key): value for key, value in (config.get("entry_by_finish") or {}).items()}
    configured_winners_seeds = max(0, int(config.get("winners_seeds") or 0))
    middle_seeds = max(0, int(config.get("middle_seeds") or 0))

    def _path_for(pool_rank: int) -> str:
        path = str(entry_by_finish.get(pool_rank, "winners") or "winners").strip().lower()
        if path == "losers":
            return "losers"
        if path == "middle":
            return "middle"
        return "winners"

    if seeding.initial in {"national_ranking", "club_power", "league_standing"}:
        winners_band = [
            entry for entry, pool_rank in selected_with_rank if _path_for(pool_rank) == "winners"
        ]
        middle_band = [
            entry for entry, pool_rank in selected_with_rank if _path_for(pool_rank) == "middle"
        ]
        losers_band = [
            entry for entry, pool_rank in selected_with_rank if _path_for(pool_rank) == "losers"
        ]
        if seeding.initial == "national_ranking":
            winners_band = _sort_entries_by_national_ranking(db, winners_band)
            middle_band = _sort_entries_by_national_ranking(db, middle_band)
            losers_band = _sort_entries_by_national_ranking(db, losers_band)
        elif seeding.initial == "club_power":
            winners_band = _sort_entries_by_club_power(db, winners_band)
            middle_band = _sort_entries_by_club_power(db, middle_band)
            losers_band = _sort_entries_by_club_power(db, losers_band)
        else:
            winners_band = _sort_entries_by_league_standing(db, winners_band)
            middle_band = _sort_entries_by_league_standing(db, middle_band)
            losers_band = _sort_entries_by_league_standing(db, losers_band)
    else:
        bands: dict[int, list[TournamentEntry]] = defaultdict(list)
        for entry, pool_rank in selected_with_rank:
            bands[pool_rank].append(entry)

        winners_band = []
        middle_band = []
        losers_band = []
        for pool_rank in sorted(bands):
            band = bands[pool_rank][:]
            if seeding.shuffle_within_band:
                rng.shuffle(band)
            path = _path_for(pool_rank)
            if path == "losers":
                losers_band.extend(band)
            elif path == "middle":
                middle_band.extend(band)
            else:
                winners_band.extend(band)

    # SIM-367: infer winners_seeds from the winners band when omitted. The old
    # default of 32 parked losers at seeds 33+ so they never opened in L-R1.
    winners_seeds = configured_winners_seeds if configured_winners_seeds > 0 else max(len(winners_band), 1)
    if len(winners_band) > winners_seeds:
        # Expand the band boundary so winners/losers seeds never collide.
        winners_seeds = len(winners_band)
    if int(config.get("winners_seeds") or 0) != winners_seeds:
        config["winners_seeds"] = winners_seeds

    seed_map: dict[int, int] = {}
    next_seed = max(1, start_seed)
    for entry in winners_band:
        seed_map[entry.team_id] = next_seed
        next_seed += 1
    # Prefer authored middle_seeds so losers stay past a fixed band boundary.
    middle_band_size = middle_seeds if middle_seeds > 0 else len(middle_band)
    if middle_band and int(config.get("middle_seeds") or 0) <= 0 and middle_band_size > 0:
        config["middle_seeds"] = middle_band_size
    middle_next = winners_seeds + 1
    for entry in middle_band:
        seed_map[entry.team_id] = middle_next
        middle_next += 1
    losers_next = winners_seeds + max(middle_band_size, len(middle_band)) + 1
    for entry in losers_band:
        seed_map[entry.team_id] = losers_next
        losers_next += 1
    return seed_map


# =============================================================================
# BETWEEN-ROUND RESEEDING
# =============================================================================


def should_shuffle_multi_elim_first_round(config: dict | None) -> bool:
    """
    Return True if the bracket's first round should be randomly shuffled.

    True when initial mode is random or legacy random_first_round is set.
    """
    seeding = parse_bracket_seeding_config(config)
    return seeding.initial == "random" or bool((config or {}).get("random_first_round"))


def order_teams_for_reseed(
    db: Session,
    stage: TournamentStage,
    teams: list[Team],
    config: dict,
    *,
    seeding: BracketSeedingConfig | None = None,
) -> list[Team]:
    """
    Order remaining teams before pairing when reseed_each_round is enabled.

    Metric is taken from seeding.reseed_metric: random shuffle, league record,
    national Elo, stored pool finish, or original entry seed (default).
    """
    seeding = seeding or parse_bracket_seeding_config(config)
    if not teams:
        return teams

    if seeding.reseed_metric == "random":
        rng = random.Random(stage.tournament_id * 1000 + stage.id + (stage.current_bracket_round or 0))
        ordered = teams[:]
        rng.shuffle(ordered)
        return ordered

    if seeding.reseed_metric == "league_standing":
        return sort_teams_by_record(teams)

    if seeding.reseed_metric == "club_power":
        from backend.club_power_ratings import rating_lookup as club_power_lookup

        power_lookup = club_power_lookup(db)

        def _club_power_key(team):
            """Reseed key: live club power Elo, then name."""
            rating = power_lookup.get(team.id, {}).get("power_rating", 0)
            return (-float(rating), team.name)

        return sorted(teams, key=_club_power_key)
    if seeding.reseed_metric == "national_ranking":
        # Mid-event reseed intentionally follows live Elo (not phase-start snapshot).
        live_lookup = rating_lookup(db)

        def sort_key(team: Team) -> tuple[float, str]:
            """Reseed key: live Nation Elo, then name."""
            nation_id = nation_id_for_team(db, team)
            rating = live_lookup.get(nation_id, {}).get("elo_rating", 0) if nation_id is not None else 0
            return (-float(rating), team.name)

        return sorted(teams, key=sort_key)

    if seeding.reseed_metric == "pool_finish":
        ranks = config.get("entry_pool_ranks") or {}
        return sorted(teams, key=lambda team: ranks.get(str(team.id), 999))

    entries = {
        entry.team_id: entry
        for entry in db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
        ).all()
    }
    # Plain: default reseed — lower entry.seed number = better bracket position.
    return sorted(
        teams,
        key=lambda team: (
            entries[team.id].seed
            if team.id in entries and entries[team.id].seed is not None
            else 999
        ),
    )
