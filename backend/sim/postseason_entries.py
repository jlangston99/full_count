# =============================================================================
# FILE GUIDE — backend/sim/postseason_entries.py
# =============================================================================
# What this file does:
#   Picks which *club teams* qualify for postseason tournaments based on
#   league standings and rules in tournament.entry_config (division winners,
#   wild cards, manual team lists, etc.).
#
# In plain English:
#   When playoffs start, this file reads the config ("top 2 per division plus
#   2 wild cards", etc.), applies tiebreakers when teams are tied, orders
#   seeds, and creates TournamentEntry rows for the bracket engine.
# =============================================================================

from __future__ import annotations

import logging
import random
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import LeagueDivision, Team, Tournament, TournamentEntry, TournamentStage
from backend.sim.tiebreakers import (
    resolve_combined_division_wildcard_spots,
    select_teams_with_tiebreakers,
    sort_teams_by_record,
)

LEAGUE_SOURCED_TYPES = frozenset({"postseason", "postseason_i", "postseason_ii"})
logger = logging.getLogger(__name__)


# -----------------------------------------------------------------------------
# Scope and pool helpers
# -----------------------------------------------------------------------------


def _teams_for_scope(teams: list[Team], scope: str, scope_id: int | None) -> list[Team]:
    """Filter teams to a division or subleague and sort by record."""
    if scope == "division" and scope_id is not None:
        return sort_teams_by_record([team for team in teams if team.division_id == scope_id])
    if scope == "subleague" and scope_id is not None:
        return sort_teams_by_record([team for team in teams if team.subleague_id == scope_id])
    return sort_teams_by_record(teams)


def _hydrate_league_records(
    db: Session,
    teams_by_league: dict[int, list[Team]],
    *,
    season: int,
) -> None:
    """Overwrite in-memory Team.wins/losses from finalized league games for this season.

    Playoff entry must not trust persisted Team.wins — those columns drift when
    tournament games also call simulate_game (wins+=1) and when regular-season
    sync lags. Qualification/seeding always use game-derived tables when games
    exist; otherwise leave Team.wins alone (tests / empty seasons).
    """
    from backend.team_records import apply_team_records, build_team_record_lookup

    for league_id, teams in teams_by_league.items():
        if not teams:
            continue
        team_ids = {team.id for team in teams}
        lookup = build_team_record_lookup(
            db,
            season=season,
            league_id=league_id,
            team_ids=team_ids,
        )
        if not any(lookup.get(team_id, (0, 0)) != (0, 0) for team_id in team_ids):
            continue
        apply_team_records(teams, lookup)


def _division_standing_map(teams: list[Team]) -> dict[int, int]:
    """Map each team id to its place within its division (1 = first)."""
    by_division: dict[int | None, list[Team]] = {}
    for team in teams:
        by_division.setdefault(team.division_id, []).append(team)
    standings: dict[int, int] = {}
    for division_teams in by_division.values():
        for index, team in enumerate(sort_teams_by_record(division_teams), start=1):
            standings[team.id] = index
    return standings


def _configured_league_ids(tournament: Tournament) -> list[int]:
    """Return league ids from entry_config or the tournament's primary league."""
    config = tournament.entry_config or {}
    league_ids = config.get("league_ids") or []
    parsed = [int(league_id) for league_id in league_ids if league_id is not None]
    if parsed:
        return parsed
    if tournament.league_id is not None:
        return [tournament.league_id]
    return []


def _teams_by_league(db: Session, league_ids: list[int]) -> dict[int, list[Team]]:
    """Load all teams for each configured league id."""
    teams_by_league: dict[int, list[Team]] = {}
    for league_id in league_ids:
        teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
        if teams:
            teams_by_league[league_id] = teams
    return teams_by_league


def _rule_league_id(rule: dict, league_ids: list[int]) -> int | None:
    """Resolve which league a rule applies to when not explicitly set."""
    rule_league_id = rule.get("league_id")
    if rule_league_id is not None:
        return int(rule_league_id)
    if len(league_ids) == 1:
        return league_ids[0]
    return None


def _boundary_tie_group(
    pool: list[Team],
    spots: int,
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> list[Team] | None:
    """Return teams tied on the cutoff line for the last qualifying spot, if any."""
    if not pool or spots <= 0:
        return None
    cutoff_index = min(spots, len(pool)) - 1
    cutoff = pool[cutoff_index]
    cutoff_record = (record_lookup or {}).get(cutoff.id, (cutoff.wins, cutoff.losses))
    tied = [
        team
        for team in pool
        if (record_lookup or {}).get(team.id, (team.wins, team.losses)) == cutoff_record
    ]
    return tied if len(tied) > 1 else None


def _wildcard_reserve_key(rule_league_id: int, subleague_id: int | None = None) -> tuple[int, int | None]:
    """Key wildcard consumption by league and optional subleague scope."""
    return (int(rule_league_id), int(subleague_id) if subleague_id is not None else None)


def _remaining_wildcard_spots(
    rules: list[dict],
    start_index: int,
    rule_league_id: int,
    league_ids: list[int],
    reserved: dict[tuple[int, int | None], int],
    *,
    subleague_id: int | None = None,
) -> int:
    """Count wildcard spots still available later in the rule list for tie resolution.

    When ``subleague_id`` is set, only league-wide wildcards and wildcards scoped
    to that subleague count — so a division tie cannot steal another subleague's
    wildcard budget.
    """
    total = 0
    for rule in rules[start_index:]:
        if rule.get("selection") != "wildcard":
            continue
        league_id = _rule_league_id(rule, league_ids)
        if league_id != rule_league_id:
            continue
        scope = rule.get("scope", "league")
        if scope == "subleague":
            if subleague_id is None or rule.get("scope_id") != subleague_id:
                continue
        elif scope not in {"league", None}:
            continue
        total += max(1, int(rule.get("spots", 1)))
    already = reserved.get(_wildcard_reserve_key(rule_league_id, subleague_id), 0)
    if subleague_id is not None:
        # League-wide reservations also reduce every subleague's remaining pool.
        already += reserved.get(_wildcard_reserve_key(rule_league_id, None), 0)
    return max(0, total - already)


def _reserve_wildcard_spots(
    rules: list[dict],
    start_index: int,
    rule_league_id: int,
    league_ids: list[int],
    reserved: dict[tuple[int, int | None], int],
    *,
    subleague_id: int | None,
    spots: int,
) -> None:
    """Track combined tie allocations against the later wildcard rules they consume."""
    league_key = _wildcard_reserve_key(rule_league_id)
    subleague_key = _wildcard_reserve_key(rule_league_id, subleague_id)
    league_capacity = 0
    subleague_capacity = 0
    for rule in rules[start_index:]:
        if rule.get("selection") != "wildcard":
            continue
        if _rule_league_id(rule, league_ids) != rule_league_id:
            continue
        scope = rule.get("scope", "league")
        rule_spots = max(1, int(rule.get("spots", 1)))
        if scope in {"league", None}:
            league_capacity += rule_spots
        elif (
            scope == "subleague"
            and subleague_id is not None
            and rule.get("scope_id") == subleague_id
        ):
            subleague_capacity += rule_spots

    league_available = max(0, league_capacity - reserved.get(league_key, 0))
    subleague_available = max(
        0,
        subleague_capacity
        - reserved.get(subleague_key, 0)
        - reserved.get(league_key, 0),
    )
    reserve_league = min(spots, league_available)
    if reserve_league:
        reserved[league_key] += reserve_league
    reserve_subleague = min(spots - reserve_league, subleague_available)
    if reserve_subleague:
        reserved[subleague_key] += reserve_subleague


def _select_from_pool(
    db: Session,
    pool: list[Team],
    spots: int,
    *,
    season: int,
    prefer_team_ids: set[int],
    rng: random.Random,
    skip: int = 0,
    mode: str = "playoff_entry",
    league_id: int | None = None,
    use_tiebreaker_games: bool | None = True,
    entry_config: dict | None = None,
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> list[Team]:
    """Select N teams from a standings pool, breaking ties per tiebreaker rules."""
    from backend.sim.tiebreaker_criteria import parse_tiebreakers

    eligible = pool[skip:] if skip else pool[:]
    # Plain: authored ladders own game-on/off; otherwise honor the caller flag.
    games_flag = None if parse_tiebreakers(entry_config) is not None else use_tiebreaker_games
    return select_teams_with_tiebreakers(
        db,
        eligible,
        spots,
        season=season,
        prefer_team_ids=prefer_team_ids,
        rng=rng,
        mode=mode,
        league_id=league_id,
        use_tiebreaker_games=games_flag,
        entry_config=entry_config,
        record_lookup=record_lookup,
    )


def _resolve_division_winner(
    db: Session,
    pool: list[Team],
    *,
    season: int,
    prefer_team_ids: set[int],
    rng: random.Random,
    league_id: int | None,
    division_count: int,
    entry_config: dict | None = None,
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> Team | None:
    """Pick one division champion, using tiebreaker games only in two-division leagues."""
    use_games = division_count <= 2
    selected = _select_from_pool(
        db,
        pool,
        1,
        season=season,
        prefer_team_ids=prefer_team_ids,
        rng=rng,
        mode="table_champion" if use_games else "playoff_entry",
        league_id=league_id,
        use_tiebreaker_games=use_games,
        entry_config=entry_config,
        record_lookup=record_lookup,
    )
    return selected[0] if selected else None


def _group_selected_by_subleague(
    selected: list[Team],
    *,
    division_winner_ids: set[int],
    wildcards_seeded_last: bool,
    within_group_key=None,
) -> list[Team]:
    """Order entrants into contiguous subleague blocks for independent pods.

    Within each subleague, optionally keep division winners ahead of wildcards.
    Subleague blocks follow ascending ``subleague_id`` (authoring / DB order).
    """
    by_sub: dict[int | None, list[Team]] = {}
    for team in selected:
        by_sub.setdefault(team.subleague_id, []).append(team)

    ordered_keys = sorted(key for key in by_sub if key is not None)
    if None in by_sub:
        ordered_keys.append(None)

    def _sort_group(group: list[Team]) -> list[Team]:
        if within_group_key is not None:
            return sorted(group, key=within_group_key)
        return sort_teams_by_record(group)

    ordered: list[Team] = []
    for key in ordered_keys:
        group = by_sub[key]
        if wildcards_seeded_last and division_winner_ids:
            winners = [team for team in group if team.id in division_winner_ids]
            wildcards = [team for team in group if team.id not in division_winner_ids]
            ordered.extend(_sort_group(winners) + _sort_group(wildcards))
        else:
            ordered.extend(_sort_group(group))
    return ordered


def _apply_final_seeding(
    selected: list[Team],
    *,
    division_winner_ids: set[int],
    all_teams: list[Team],
    seeding: dict,
) -> list[Team]:
    """Reorder qualified teams according to seeding preferences in config."""
    order = seeding.get("order", "rule_order")
    group_pods = bool(seeding.get("group_by_subleague"))
    # Contiguous pods for independent_bracket_count (2/4 subleagues) — keep
    # subleague blocks together even when order is league_standing.
    if group_pods:
        within_key = None
        winners_last = bool(seeding.get("wildcards_seeded_last"))
        winner_ids = division_winner_ids
        if order == "league_standing":
            league_rank = {
                team.id: index for index, team in enumerate(sort_teams_by_record(all_teams), start=1)
            }
            within_key = lambda team: league_rank.get(team.id, 999)
            winners_last = False
            winner_ids = set()
        elif order == "division_standing":
            division_rank = _division_standing_map(all_teams)
            league_rank = {
                team.id: index for index, team in enumerate(sort_teams_by_record(all_teams), start=1)
            }
            within_key = lambda team: (
                division_rank.get(team.id, 999),
                league_rank.get(team.id, 999),
            )
            winners_last = False
            winner_ids = set()
        return _group_selected_by_subleague(
            selected,
            division_winner_ids=winner_ids,
            wildcards_seeded_last=winners_last,
            within_group_key=within_key,
        )
    if order == "league_standing":
        league_rank = {team.id: index for index, team in enumerate(sort_teams_by_record(all_teams), start=1)}
        return sorted(selected, key=lambda team: league_rank.get(team.id, 999))
    if order == "division_standing":
        division_rank = _division_standing_map(all_teams)
        league_rank = {team.id: index for index, team in enumerate(sort_teams_by_record(all_teams), start=1)}
        return sorted(selected, key=lambda team: (division_rank.get(team.id, 999), league_rank.get(team.id, 999)))
    if seeding.get("wildcards_seeded_last") and division_winner_ids:
        division_winners = [team for team in selected if team.id in division_winner_ids]
        wildcards = [team for team in selected if team.id not in division_winner_ids]
        return sort_teams_by_record(division_winners) + sort_teams_by_record(wildcards)
    return selected


def _entry_config_has_wildcard_rules(config: dict | None) -> bool:
    """True when entry_config includes at least one wildcard selection rule."""
    rules = (config or {}).get("rules") or []
    return any(rule.get("selection") == "wildcard" for rule in rules)


def repair_entry_config_wildcards_seeded_last(config: dict | None) -> tuple[dict, bool]:
    """Backfill winners-first seeding for legacy wildcard configs missing the flag.

    Skips when ``seeding.order`` is ``league_standing`` (wildcards may rank above
    winners by record) or when ``wildcards_seeded_last`` is already present.
    """
    config = dict(config or {})
    if not _entry_config_has_wildcard_rules(config):
        return config, False
    seeding = dict(config.get("seeding") or {})
    if seeding.get("order") == "league_standing":
        return config, False
    if "wildcards_seeded_last" in seeding:
        return config, False
    seeding["wildcards_seeded_last"] = True
    config["seeding"] = seeding
    return config, True


def _ensure_league_leaders_qualify(
    selected: list[Team],
    teams_by_league: dict[int, list[Team]],
    rules: list[dict],
    league_ids: list[int],
) -> list[Team]:
    """Force regular-season #1 into a league-scope top_n field if the resolver dropped them."""
    field = list(selected)
    selected_ids = {team.id for team in field}
    leaders: list[Team] = []
    for rule in rules:
        if rule.get("selection", "top_n") != "top_n":
            continue
        if rule.get("scope", "league") != "league":
            continue
        rule_league_id = _rule_league_id(rule, league_ids)
        if rule_league_id is None:
            continue
        pool = sort_teams_by_record(teams_by_league.get(rule_league_id, []))
        if not pool:
            continue
        leader = pool[0]
        if leader.id not in selected_ids:
            leaders.append(leader)
            selected_ids.add(leader.id)
    if not leaders:
        return field
    original_len = len(field)
    merged = leaders + [team for team in field if team.id not in {row.id for row in leaders}]
    if original_len:
        merged = merged[:original_len]
    return merged


# -----------------------------------------------------------------------------
# Main resolution and assembly
# -----------------------------------------------------------------------------


def resolve_entry_config_teams(db: Session, tournament: Tournament) -> list[tuple[Team, int]]:
    """Resolve postseason entrants from league standings using tournament.entry_config."""
    config = tournament.entry_config or {}
    rules = config.get("rules") or []
    league_ids = _configured_league_ids(tournament)
    if not rules or not league_ids:
        return []

    teams_by_league = _teams_by_league(db, league_ids)
    if not teams_by_league:
        return []

    _hydrate_league_records(db, teams_by_league, season=tournament.season)

    all_teams = [team for teams in teams_by_league.values() for team in teams]
    league_id = league_ids[0]
    division_count = len(
        db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league_id)).all()
    )

    selected: list[Team] = []
    seen: set[int] = set()
    division_winner_ids: set[int] = set()
    rng = random.Random(tournament.id * 10_000 + tournament.season)
    seeding = config.get("seeding") or {}

    wildcard_spots_reserved: dict[tuple[int, int | None], int] = defaultdict(int)

    for rule_index, rule in enumerate(rules):
        rule_league_id = _rule_league_id(rule, league_ids)
        if rule_league_id is None:
            continue

        scope = rule.get("scope", "league")
        scope_id = rule.get("scope_id")
        if scope in {"division", "subleague"} and scope_id is None:
            continue

        selection = rule.get("selection", "top_n")
        spots = max(1, int(rule.get("spots", 1)))
        after = max(0, int(rule.get("after", 0)))
        pool = _teams_for_scope(teams_by_league.get(rule_league_id, []), scope, scope_id)

        division_winner_candidate_ids: set[int] = set()
        candidates: list[Team] = []

        if selection == "wildcard":
            wildcard_sub_id = int(scope_id) if scope == "subleague" and scope_id is not None else None
            reserve_key = _wildcard_reserve_key(rule_league_id, wildcard_sub_id)
            reserved_here = wildcard_spots_reserved.get(reserve_key, 0)
            if wildcard_sub_id is not None:
                reserved_here += wildcard_spots_reserved.get(
                    _wildcard_reserve_key(rule_league_id, None), 0
                )
            remaining_spots = max(0, spots - reserved_here)
            if remaining_spots <= 0:
                wildcard_spots_reserved[reserve_key] = 0
                continue
            eligible = sort_teams_by_record([team for team in pool if team.id not in seen])
            candidates = _select_from_pool(
                db,
                eligible,
                remaining_spots,
                season=tournament.season,
                prefer_team_ids=seen,
                rng=rng,
                mode="playoff_entry",
                league_id=rule_league_id,
                use_tiebreaker_games=division_count <= 2,
                entry_config=config,
            )
            wildcard_spots_reserved[reserve_key] = 0
        elif scope == "division" and selection != "wildcard":
            division_record_lookup = None
            if config.get("division_standings_basis") == "division_games":
                from backend.team_records import build_division_record_lookup

                candidate_ids = {team.id for team in pool}
                division_record_lookup = build_division_record_lookup(
                    db,
                    season=tournament.season,
                    league_id=rule_league_id,
                    division_id=int(scope_id),
                    team_ids=candidate_ids,
                )
                if not any(wins or losses for wins, losses in division_record_lookup.values()):
                    logger.warning(
                        "No completed intra-division games for league %s division %s in season %s; "
                        "using overall records for postseason qualification.",
                        rule_league_id,
                        scope_id,
                        tournament.season,
                    )
                    division_record_lookup = None
                pool = sort_teams_by_record(pool, division_record_lookup)

            tie_group = _boundary_tie_group(pool, spots, division_record_lookup)
            division_subleague_id = None
            if pool:
                division_subleague_id = pool[0].subleague_id
            elif scope_id is not None:
                division_row = db.get(LeagueDivision, int(scope_id))
                if division_row is not None:
                    division_subleague_id = division_row.subleague_id
            wildcard_budget = _remaining_wildcard_spots(
                rules,
                rule_index + 1,
                rule_league_id,
                league_ids,
                wildcard_spots_reserved,
                subleague_id=division_subleague_id,
            )
            combined_wildcard_spots = 0
            # Plain: When many teams tie for division spots, some may qualify as wildcards too.
            # Skip when the whole pool is 0-0 (no season table yet) — otherwise one
            # division can swallow every league wildcard via a fake mass tie.
            record_source = division_record_lookup or {
                team.id: (team.wins, team.losses) for team in tie_group or []
            }
            real_records = bool(
                tie_group
                and any(wins or losses for wins, losses in record_source.values())
            )
            if (
                tie_group
                and real_records
                and len(tie_group) > spots
                and wildcard_budget > 0
                and all(team.division_id == scope_id for team in tie_group)
            ):
                combined_wildcard_spots = min(wildcard_budget, len(tie_group) - spots)

            if combined_wildcard_spots > 0:
                div_winners, wildcards = resolve_combined_division_wildcard_spots(
                    db,
                    tie_group,
                    division_spots=spots,
                    wildcard_spots=combined_wildcard_spots,
                    season=tournament.season,
                    prefer_team_ids=seen,
                    rng=rng,
                    division_count=division_count,
                    league_id=rule_league_id,
                    entry_config=config,
                    division_record_lookup=division_record_lookup,
                )
                candidates = div_winners + wildcards
                division_winner_candidate_ids = {team.id for team in div_winners}
                _reserve_wildcard_spots(
                    rules,
                    rule_index + 1,
                    rule_league_id,
                    league_ids,
                    wildcard_spots_reserved,
                    subleague_id=division_subleague_id,
                    spots=combined_wildcard_spots,
                )
            elif spots == 1:
                winner = _resolve_division_winner(
                    db,
                    pool,
                    season=tournament.season,
                    prefer_team_ids=seen,
                    rng=rng,
                    league_id=rule_league_id,
                    division_count=division_count,
                    entry_config=config,
                    record_lookup=division_record_lookup,
                )
                candidates = [winner] if winner is not None else []
                if winner is not None:
                    division_winner_candidate_ids = {winner.id}
            else:
                candidates = _select_from_pool(
                    db,
                    pool,
                    spots,
                    season=tournament.season,
                    prefer_team_ids=seen,
                    rng=rng,
                    skip=0,
                    mode="playoff_entry",
                    league_id=rule_league_id,
                    use_tiebreaker_games=division_count <= 2,
                    entry_config=config,
                    record_lookup=division_record_lookup,
                )
                division_winner_candidate_ids = {team.id for team in candidates}
        else:
            # Plain: league-scope top_n must never skip the table leader (`after` is
            # wildcard leftover from authoring; wildcards already exclude `seen`).
            candidates = _select_from_pool(
                db,
                pool,
                spots,
                season=tournament.season,
                prefer_team_ids=seen,
                rng=rng,
                skip=0 if selection == "top_n" else after,
                mode="playoff_entry",
                league_id=rule_league_id,
                use_tiebreaker_games=division_count <= 2,
                entry_config=config,
            )

        for team in candidates:
            if team is None or team.id in seen:
                continue
            selected.append(team)
            seen.add(team.id)
            if team.id in division_winner_candidate_ids:
                division_winner_ids.add(team.id)

    selected = _ensure_league_leaders_qualify(selected, teams_by_league, rules, league_ids)
    selected = _apply_final_seeding(
        selected,
        division_winner_ids=division_winner_ids,
        all_teams=all_teams,
        seeding=seeding,
    )
    return [(team, seed) for seed, team in enumerate(selected, start=1)]


def resolve_manual_entry_teams(db: Session, tournament: Tournament) -> list[tuple[Team, int]]:
    """Resolve fixed club entrants from entry_config.team_ids."""
    config = tournament.entry_config or {}
    team_ids = config.get("team_ids") or []
    resolved: list[tuple[Team, int]] = []
    for seed, team_id in enumerate(team_ids, start=1):
        team = db.get(Team, int(team_id))
        if team is None or team.league_id is None:
            continue
        resolved.append((team, seed))
    return resolved


def _series_runtime_has_results(config: dict | None) -> bool:
    """True when stage.config series_wins / me_state show any decided play."""
    cfg = config or {}
    series_wins = cfg.get("series_wins") or {}
    for pair in series_wins.values():
        if isinstance(pair, dict) and any(int(value or 0) > 0 for value in pair.values()):
            return True
    me_state = cfg.get("me_state") or {}
    if me_state.get("champion_team_id"):
        return True
    loss_counts = cfg.get("loss_counts") or {}
    if any(int(value or 0) > 0 for value in loss_counts.values()):
        return True
    return False


def _club_playoff_has_real_results(db: Session, tournament: Tournament, stage: TournamentStage) -> bool:
    """True once a club playoff has final games or decided entry/series outcomes.

    Scheduled-only ghost rows (common after initialize + pause) are not real results
    and may be cleared so the field can be re-resolved from standings.
    """
    from backend.models import Game
    from sqlalchemy import func

    existing = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    )
    if any(entry.status in {"champion", "eliminated"} for entry in existing):
        # Cloned/stale status without a played game must not freeze a wrong field.
        final_games = db.scalar(
            select(func.count())
            .select_from(Game)
            .where(Game.tournament_id == tournament.id, Game.status == "final")
        ) or 0
        if final_games > 0:
            return True
    if stage.status == "complete":
        return True
    if _series_runtime_has_results(stage.config):
        return True
    final_games = db.scalar(
        select(func.count())
        .select_from(Game)
        .where(Game.tournament_id == tournament.id, Game.status == "final")
    ) or 0
    return final_games > 0


def _clear_ghost_club_playoff_schedule(db: Session, tournament: Tournament, stage: TournamentStage) -> bool:
    """Delete unplayed tournament games and strip cloned runtime bracket state."""
    from backend.models import Game, TournamentGame
    from backend.tournament_recurrence import STAGE_RUNTIME_CONFIG_KEYS, strip_stage_runtime_config
    from sqlalchemy.orm.attributes import flag_modified

    changed = False
    tournament_games = list(
        db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
    )
    game_ids = {tg.game_id for tg in tournament_games if tg.game_id is not None}
    for tg in tournament_games:
        db.delete(tg)
        changed = True
    # Plain: flush TG deletes before Game deletes so FKs do not trip.
    if changed:
        db.flush()

    if game_ids:
        for game in db.scalars(select(Game).where(Game.id.in_(game_ids))).all():
            # Plain: only wipe non-final ghosts — never delete played results here.
            if game.status == "final":
                continue
            db.delete(game)
            changed = True
    # Orphan scheduled games linked to the tournament but missing TournamentGame rows.
    for game in db.scalars(
        select(Game).where(
            Game.tournament_id == tournament.id,
            Game.status != "final",
        )
    ).all():
        db.delete(game)
        changed = True
    if game_ids or changed:
        db.flush()

    config = dict(stage.config or {})
    if any(key in config for key in STAGE_RUNTIME_CONFIG_KEYS):
        stage.config = strip_stage_runtime_config(config)
        flag_modified(stage, "config")
        changed = True
    if stage.current_bracket_round is not None:
        stage.current_bracket_round = None
        changed = True
    if stage.status == "in_progress":
        # Plain: force initialize_stage on the next sim day with the corrected field.
        stage.status = "pending"
        changed = True
    if changed:
        db.flush()
    return changed


def _write_club_entries(
    db: Session,
    tournament: Tournament,
    stage: TournamentStage,
    resolved: list[tuple[Team, int]],
) -> None:
    """Replace all entries for a club playoff stage with the resolved field."""
    existing = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    )
    for entry in existing:
        db.delete(entry)
    db.flush()
    for team, seed in resolved:
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    if resolved and tournament.status == "upcoming":
        tournament.status = "in_progress"
    db.flush()


def assemble_club_entries(db: Session, tournament: Tournament) -> Tournament:
    """Create or refresh club playoff entries from entry_config while unplayed.

    If entries already exist but no final games / decided series yet, re-resolve
    from standings (hydrate path) so mid-season locks and stale Team.wins cannot
    freeze the wrong field into the first postseason sim day.
    """
    if tournament.team_source != "club":
        return tournament

    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        return tournament

    config = dict(tournament.entry_config or {})
    repaired_config, config_changed = repair_entry_config_wildcards_seeded_last(config)
    if config_changed:
        tournament.entry_config = repaired_config
        config = repaired_config
        db.flush()

    existing = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    )
    if existing and _club_playoff_has_real_results(db, tournament, stage):
        return tournament

    if config.get("team_ids"):
        resolved = resolve_manual_entry_teams(db, tournament)
    elif config.get("rules"):
        resolved = resolve_entry_config_teams(db, tournament)
    else:
        return tournament
    if not resolved:
        return tournament

    expected_by_seed = {seed: team.id for team, seed in resolved}
    existing_by_seed = {entry.seed: entry.team_id for entry in existing if entry.seed is not None}
    if existing and existing_by_seed == expected_by_seed:
        return tournament

    if existing or _series_runtime_has_results(stage.config) or stage.current_bracket_round is not None:
        _clear_ghost_club_playoff_schedule(db, tournament, stage)
    _write_club_entries(db, tournament, stage, resolved)
    return tournament


def assemble_postseason_entries(db: Session, tournament: Tournament) -> Tournament:
    """Legacy alias for club entry assembly on postseason tournaments."""
    return assemble_club_entries(db, tournament)


def repair_unstarted_league_playoff_entries(db: Session) -> bool:
    """Re-resolve club playoff fields when the bracket has not played any games yet.

    Safe for upcoming/pending/in_progress tournaments with no final games and no
    champion/eliminated entries — including scheduled-only ghost brackets.
    Completed seasons and brackets with real results are left alone.

    Intended for seed / load maintenance — not the interactive next-event hot path
    (SIM-353). Per-round club play uses ``assemble_club_entries`` for the active
    tournament only.
    """
    from backend.models import Game

    changed = False
    tournaments = db.scalars(
        select(Tournament).where(
            Tournament.type.in_(tuple(LEAGUE_SOURCED_TYPES)),
            Tournament.team_source == "club",
            Tournament.status != "complete",
        )
    ).all()
    if not tournaments:
        return False

    # Resolving a tournament hydrates Team.wins/losses for that tournament's
    # season. Keep one pre-repair snapshot so each tournament starts from the
    # same persisted records instead of inheriting the prior tournament's
    # season table through the shared identity map.
    record_snapshot = {
        team_id: (wins, losses)
        for team_id, wins, losses in db.execute(
            select(Team.id, Team.wins, Team.losses)
        ).all()
    }

    def restore_record_snapshot() -> None:
        for team_id, (wins, losses) in record_snapshot.items():
            team = db.get(Team, team_id)
            if team is not None:
                team.wins, team.losses = wins, losses

    # One scan: tournaments that already have a final game need no re-resolve.
    played_ids = {
        tid
        for tid in db.scalars(
            select(Game.tournament_id)
            .where(
                Game.tournament_id.in_([t.id for t in tournaments]),
                Game.status == "final",
            )
            .distinct()
        ).all()
        if tid is not None
    }

    for tournament in tournaments:
        if tournament.id in played_ids:
            continue
        config = dict(tournament.entry_config or {})
        if not config.get("rules"):
            continue
        repaired_config, config_changed = repair_entry_config_wildcards_seeded_last(config)
        if config_changed:
            tournament.entry_config = repaired_config
            config = repaired_config
            changed = True
            db.flush()
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        )
        if stage is None:
            continue
        if _club_playoff_has_real_results(db, tournament, stage):
            continue

        try:
            restore_record_snapshot()
            expected = resolve_entry_config_teams(db, tournament)
        except Exception:
            # Plain: never let a broken tiebreaker/sim during repair take down API startup.
            db.rollback()
            continue
        finally:
            restore_record_snapshot()
        if not expected:
            continue
        expected_by_seed = {seed: team.id for team, seed in expected}
        existing = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
        )
        existing_by_seed = {entry.seed: entry.team_id for entry in existing if entry.seed is not None}
        if existing_by_seed == expected_by_seed:
            continue

        _clear_ghost_club_playoff_schedule(db, tournament, stage)
        _write_club_entries(db, tournament, stage, expected)
        changed = True
    if changed:
        db.flush()
    return changed
