"""
FILE GUIDE — offseason trades (SIM-225)
======================================
What this file does:
    During the offseason, clubs in the same league swap 1–3 active pros when
    both sides do not worsen a positional need score and the overall-rating
    sums sit inside a ±15% fairness band. A commissioner can force the same
    roster swap, including a reverse trade that undoes an earlier one.

Who calls it:
    The offseason apply step normalizes the free-agent pool, runs this window
    on post-retirement holes, then runs free-agency signings. Trades must
    precede FA signings or the pool fills every hole and no deals fire. Also
    POST /api/transactions/override/trade.

Key concepts:
    - Need score: holes versus the 18-man target roster, plus how far each
      starter sits below a 100 overall. Lower is better.
    - Surplus: pros beyond the target count at a position, plus soft surplus —
      the weakest pro at a full position the counterpart still needs (keeps
      complementary hole pairs cheap to search).
    - Fairness: the smaller overall sum must be at least 85% of the larger.
    - Cap: two trades per club per window. Forced trades ignore the cap,
      the need check, and the fairness band.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from itertools import combinations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Player, PlayerSeasonStats, PlayerSkills, Team, TransactionLog
from backend.sim.development import TARGET_ROSTER_SHAPE
from backend.sql_chunks import iter_id_chunks
from backend.transaction_log import log_transaction


# Smaller package must be at least this share of the larger package.
FAIRNESS_BAND = 0.15
MAX_TRADES_PER_TEAM = 2
MAX_PLAYERS_PER_SIDE = 3
# Bound the search. Enough room for one soft piece per unique position (~12)
# plus a couple of true count-extras.
MAX_SURPLUS_CANDIDATES = 14
# A missing target slot costs as much as a 0-overall starter.
HOLE_PENALTY = 100

TARGET_COUNTS: Counter[str] = Counter(TARGET_ROSTER_SHAPE)

# (players leaving the first club, players leaving the second club).
# Smaller complementary packs first — a 1-for-1 hole swap is enough and cheap.
_PACKAGE_SHAPES: tuple[tuple[int, int], ...] = (
    (1, 1),
    (2, 1),
    (1, 2),
    (2, 2),
    (3, 1),
    (1, 3),
    (3, 2),
    (2, 3),
    (3, 3),
)


def passes_fairness_band(
    sum_out: int,
    sum_in: int,
    *,
    band: float = FAIRNESS_BAND,
) -> bool:
    """True when the two overall sums are within ±band of each other."""
    left = int(sum_out)
    right = int(sum_in)
    if left < 0 or right < 0:
        return False
    high = max(left, right)
    low = min(left, right)
    if high == 0:
        return True
    allowed_percent = int(round((1.0 - band) * 100))
    return low * 100 >= high * allowed_percent


def need_score(players: list[Player], overalls: dict[int, int]) -> int:
    """Lower means the roster is closer to a full, strong target shape."""
    grouped = _by_position(players, overalls)
    score = 0
    for position, target in TARGET_COUNTS.items():
        group = grouped.get(position, [])
        short = max(0, target - len(group))
        score += short * HOLE_PENALTY
        for player in group[:target]:
            score += max(0, HOLE_PENALTY - int(overalls.get(player.id, 40)))
    return score


def run_trade_window(db: Session, season: int, rng: random.Random | None = None) -> dict:
    """Propose and execute fair offseason swaps. Does not commit."""
    rng = rng or random.Random()
    season = int(season)
    leagues = db.scalars(select(Team.league_id).where(Team.league_id.is_not(None)).distinct()).all()
    trades: list[dict] = []
    for league_id in sorted(int(league_id) for league_id in leagues if league_id is not None):
        trades.extend(_trade_league(db, league_id, season, rng))
    return {"season": season, "trade_count": len(trades), "trades": trades}


def execute_trade(
    db: Session,
    *,
    season: int,
    from_team_id: int,
    to_team_id: int,
    player_ids_out: list[int],
    player_ids_in: list[int],
    source: str = "ai",
) -> dict:
    """
    Swap club assignment for the two packages and write one trade log row.

    ``players_out`` leave ``from_team_id``. ``players_in`` leave ``to_team_id``.
    Forced commissioner trades use source ``commissioner`` and skip the window's
    fairness and need checks. This function still requires two different clubs
    in one league and 1–3 active pros on each side.
    """
    season = int(season)
    from_team_id = int(from_team_id)
    to_team_id = int(to_team_id)
    out_ids = [int(player_id) for player_id in player_ids_out]
    in_ids = [int(player_id) for player_id in player_ids_in]
    from_team, to_team = _validated_clubs(db, from_team_id, to_team_id)
    out_players = _validated_side(db, out_ids, from_team, "sending")
    in_players = _validated_side(db, in_ids, to_team, "receiving")
    if set(out_ids) & set(in_ids):
        raise ValueError("A player cannot be on both sides of a trade.")

    overalls = _overalls_for(db, out_players + in_players, season)
    for player in out_players:
        _move_player(db, player, to_team_id, season)
    for player in in_players:
        _move_player(db, player, from_team_id, season)

    from_label = _club_label(from_team)
    to_label = _club_label(to_team)
    sum_out = sum(overalls[player.id] for player in out_players)
    sum_in = sum(overalls[player.id] for player in in_players)
    out_names = ", ".join(player.name for player in out_players)
    in_names = ", ".join(player.name for player in in_players)
    headline = f"{from_label} trade {out_names} to {to_label} for {in_names}"
    if len(headline) > 255:
        headline = headline[:252] + "..."
    detail = f"{len(out_players)}-for-{len(in_players)} · overall {sum_out} for {sum_in}"
    if source == "commissioner":
        detail = f"Commissioner trade · {detail}"
    else:
        detail = f"Offseason trade window · {detail}"

    payload = {
        "from_team_ids": [from_team_id],
        "to_team_ids": [to_team_id],
        "from_team_name": from_label,
        "to_team_name": to_label,
        "players_out": [_player_payload(player, overalls, from_team_id, to_team_id) for player in out_players],
        "players_in": [_player_payload(player, overalls, to_team_id, from_team_id) for player in in_players],
    }
    row = log_transaction(
        db,
        season=season,
        event_type="trade",
        headline=headline,
        detail=detail,
        team_id=from_team_id,
        player_id=out_players[0].id,
        nation_id=out_players[0].nation_id,
        payload=payload,
        source=source,
    )
    db.flush()
    return {
        "transaction_id": row.id,
        "headline": headline,
        "detail": detail,
        "season": season,
        "from_team_id": from_team_id,
        "to_team_id": to_team_id,
        "from_team_ids": [from_team_id],
        "to_team_ids": [to_team_id],
        "player_ids_out": out_ids,
        "player_ids_in": in_ids,
        "payload": row.payload,
    }


def undo_trade(db: Session, transaction_id: int, *, season: int | None = None) -> dict:
    """Force the reverse of a logged two-club trade. Does not commit."""
    row = db.get(TransactionLog, int(transaction_id))
    if row is None or row.event_type != "trade":
        raise ValueError("Trade transaction not found.")
    payload = row.payload if isinstance(row.payload, dict) else {}
    from_ids = [int(team_id) for team_id in payload.get("from_team_ids") or []]
    to_ids = [int(team_id) for team_id in payload.get("to_team_ids") or []]
    if len(from_ids) != 1 or len(to_ids) != 1:
        raise ValueError("Only a two-club trade can be reversed.")
    out_ids = [_entry_player_id(entry) for entry in payload.get("players_out") or []]
    in_ids = [_entry_player_id(entry) for entry in payload.get("players_in") or []]
    if not out_ids or not in_ids:
        raise ValueError("Trade payload is missing players.")
    # Original outgoing players now sit on the other club. Send both packages home.
    return execute_trade(
        db,
        season=int(season if season is not None else row.season),
        from_team_id=to_ids[0],
        to_team_id=from_ids[0],
        player_ids_out=out_ids,
        player_ids_in=in_ids,
        source="commissioner",
    )


def _trade_league(db: Session, league_id: int, season: int, rng: random.Random) -> list[dict]:
    teams = db.scalars(select(Team).where(Team.league_id == league_id).order_by(Team.id)).all()
    if len(teams) < 2:
        return []
    team_ids = [team.id for team in teams]
    players: list[Player] = []
    for chunk in iter_id_chunks(team_ids):
        players.extend(
            db.scalars(
                select(Player).where(
                    Player.team_id.in_(chunk),
                    Player.is_active.is_(True),
                    Player.player_status == "pro",
                )
            ).all()
        )
    overalls = _overalls_for(db, players, season)
    rosters: dict[int, list[Player]] = defaultdict(list)
    for player in players:
        if player.team_id is not None:
            rosters[player.team_id].append(player)

    order = list(team_ids)
    rng.shuffle(order)
    used = Counter()
    executed: list[dict] = []
    for from_team_id, to_team_id in combinations(order, 2):
        if used[from_team_id] >= MAX_TRADES_PER_TEAM or used[to_team_id] >= MAX_TRADES_PER_TEAM:
            continue
        deal = _best_deal(rosters[from_team_id], rosters[to_team_id], overalls)
        if deal is None:
            continue
        out_players, in_players = deal
        result = execute_trade(
            db,
            season=season,
            from_team_id=from_team_id,
            to_team_id=to_team_id,
            player_ids_out=[player.id for player in out_players],
            player_ids_in=[player.id for player in in_players],
            source="ai",
        )
        out_ids = {player.id for player in out_players}
        in_ids = {player.id for player in in_players}
        moved_out = [player for player in rosters[from_team_id] if player.id in out_ids]
        moved_in = [player for player in rosters[to_team_id] if player.id in in_ids]
        rosters[from_team_id] = [player for player in rosters[from_team_id] if player.id not in out_ids] + moved_in
        rosters[to_team_id] = [player for player in rosters[to_team_id] if player.id not in in_ids] + moved_out
        used[from_team_id] += 1
        used[to_team_id] += 1
        executed.append(result)
    return executed


def _best_deal(
    side_a: list[Player],
    side_b: list[Player],
    overalls: dict[int, int],
) -> tuple[list[Player], list[Player]] | None:
    """Return the surplus swap that helps both clubs the most, if one is fair."""
    holes_a = _hole_positions(side_a)
    holes_b = _hole_positions(side_b)
    # Soft-offer only positions the other club still needs — keeps the search small
    # and focuses on complementary hole fills that actually fire in the window.
    surplus_a = _surplus_players(side_a, overalls, offerable=holes_b)
    surplus_b = _surplus_players(side_b, overalls, offerable=holes_a)
    if not surplus_a or not surplus_b:
        return None
    score_a = need_score(side_a, overalls)
    score_b = need_score(side_b, overalls)
    best: tuple[int, int, tuple[int, tuple[int, ...]], list[Player], list[Player]] | None = None
    for size_a, size_b in _PACKAGE_SHAPES:
        if len(surplus_a) < size_a or len(surplus_b) < size_b:
            continue
        shape_best = best
        for package_a in combinations(surplus_a, size_a):
            for package_b in combinations(surplus_b, size_b):
                sum_a = sum(overalls.get(player.id, 40) for player in package_a)
                sum_b = sum(overalls.get(player.id, 40) for player in package_b)
                if not passes_fairness_band(sum_a, sum_b):
                    continue
                leaving_a = {player.id for player in package_a}
                leaving_b = {player.id for player in package_b}
                next_a = [player for player in side_a if player.id not in leaving_a] + list(package_b)
                next_b = [player for player in side_b if player.id not in leaving_b] + list(package_a)
                gain_a = score_a - need_score(next_a, overalls)
                gain_b = score_b - need_score(next_b, overalls)
                # Allow break-even (0) so complementary hole swaps of equal
                # overall can clear; reject any side that gets worse.
                if gain_a < 0 or gain_b < 0:
                    continue
                filled_a = holes_a - _hole_positions(next_a)
                filled_b = holes_b - _hole_positions(next_b)
                gain = gain_a + gain_b
                true_extra_swap = _all_true_extras(package_a, side_a) and _all_true_extras(package_b, side_b)
                # Break-even same-position churn fills nothing — skip unless both
                # sides are moving true count-extras (depth rebalance after FA).
                if gain == 0 and (not filled_a or not filled_b) and not true_extra_swap:
                    continue
                holes_filled = len(filled_a) + len(filled_b)
                key = (size_a + size_b, tuple(sorted(player.id for player in package_a + package_b)))
                candidate = (gain, holes_filled, key, list(package_a), list(package_b))
                if best is None or candidate[:3] > best[:3]:
                    best = candidate
        # A 1-for-1 that fills a hole on each side is good enough — skip bigger packs.
        if (
            size_a == 1
            and size_b == 1
            and best is not None
            and best is not shape_best
            and best[1] >= 2
        ):
            return best[3], best[4]
    if best is None:
        return None
    return best[3], best[4]


def _hole_positions(players: list[Player]) -> set[str]:
    """Positions still short of the target roster count."""
    counts: Counter[str] = Counter(player.position for player in players)
    return {position for position, target in TARGET_COUNTS.items() if counts[position] < target}


def _surplus_players(
    players: list[Player],
    overalls: dict[int, int],
    *,
    offerable: set[str] | None = None,
) -> list[Player]:
    """True extras beyond target, plus soft surplus aimed at the counterpart's holes."""
    grouped = _by_position(players, overalls)
    has_hole = any(len(grouped.get(position, [])) < target for position, target in TARGET_COUNTS.items())
    true_extras: list[Player] = []
    soft: list[Player] = []
    seen: set[int] = set()
    for position, group in grouped.items():
        target = TARGET_COUNTS.get(position, 0)
        for player in group[target:]:
            if player.id not in seen:
                true_extras.append(player)
                seen.add(player.id)
        # Soft surplus: weakest at a full position the other club still needs.
        if (
            has_hole
            and target > 0
            and len(group) >= target
            and (offerable is None or position in offerable)
        ):
            weakest = group[-1]
            if weakest.id not in seen:
                soft.append(weakest)
                seen.add(weakest.id)
    true_extras.sort(key=lambda player: (overalls.get(player.id, 40), player.id))
    soft.sort(key=lambda player: (overalls.get(player.id, 40), player.id))
    combined = true_extras + soft
    return combined[:MAX_SURPLUS_CANDIDATES]


def _all_true_extras(package: tuple[Player, ...] | list[Player], roster: list[Player]) -> bool:
    """True when every packaged player sits beyond the target count at their spot."""
    counts: Counter[str] = Counter(player.position for player in roster)
    remaining = Counter(counts)
    for player in package:
        target = TARGET_COUNTS.get(player.position, 0)
        if remaining[player.position] <= target:
            return False
        remaining[player.position] -= 1
    return bool(package)


def _by_position(players: list[Player], overalls: dict[int, int]) -> dict[str, list[Player]]:
    grouped: dict[str, list[Player]] = defaultdict(list)
    for player in players:
        grouped[player.position].append(player)
    for group in grouped.values():
        group.sort(key=lambda player: (-int(overalls.get(player.id, 40)), player.id))
    return grouped


def _validated_clubs(db: Session, from_team_id: int, to_team_id: int) -> tuple[Team, Team]:
    if from_team_id == to_team_id:
        raise ValueError("A trade needs two different clubs.")
    from_team = db.get(Team, from_team_id)
    to_team = db.get(Team, to_team_id)
    if from_team is None or to_team is None:
        raise ValueError("Club not found.")
    if from_team.league_id is None or to_team.league_id is None:
        raise ValueError("Trades are between club teams only.")
    if from_team.league_id != to_team.league_id:
        raise ValueError("Both clubs must be in the same league.")
    return from_team, to_team


def _validated_side(db: Session, player_ids: list[int], team: Team, role: str) -> list[Player]:
    if not 1 <= len(player_ids) <= MAX_PLAYERS_PER_SIDE:
        raise ValueError("Each side of a trade must include 1 to 3 players.")
    if len(set(player_ids)) != len(player_ids):
        raise ValueError("A player is listed twice on the same side.")
    label = _club_label(team)
    players: list[Player] = []
    for player_id in player_ids:
        player = db.get(Player, player_id)
        if player is None:
            raise ValueError(f"Player {player_id} not found.")
        if not player.is_active or getattr(player, "player_status", "pro") != "pro":
            raise ValueError(f"{player.name} is not an active pro and cannot be traded.")
        if player.team_id != team.id:
            raise ValueError(f"{player.name} is not on {label} ({role} side).")
        players.append(player)
    return players


def _move_player(db: Session, player: Player, new_team_id: int, season: int) -> None:
    old_team_id = player.team_id
    player.team_id = new_team_id
    if old_team_id is None:
        return
    stat_rows = db.scalars(
        select(PlayerSeasonStats).where(
            PlayerSeasonStats.player_id == player.id,
            PlayerSeasonStats.season.in_((int(season), int(season) + 1)),
            PlayerSeasonStats.team_id == old_team_id,
        )
    ).all()
    for stat in stat_rows:
        stat.team_id = new_team_id


def _overalls_for(db: Session, players: list[Player], season: int) -> dict[int, int]:
    """Latest overall on this offseason year or the development year just written."""
    overalls = {player.id: 40 for player in players}
    seasons = (int(season), int(season) + 1)
    best_season = {player.id: -1 for player in players}
    for chunk in iter_id_chunks([player.id for player in players]):
        rows = db.scalars(
            select(PlayerSkills).where(
                PlayerSkills.player_id.in_(chunk),
                PlayerSkills.season.in_(seasons),
            )
        ).all()
        for row in rows:
            previous = best_season.get(row.player_id, -1)
            if int(row.season) >= previous:
                best_season[row.player_id] = int(row.season)
                overalls[row.player_id] = int(row.overall or 40)
    return overalls


def _player_payload(player: Player, overalls: dict[int, int], from_team_id: int, to_team_id: int) -> dict:
    return {
        "player_id": player.id,
        "name": player.name,
        "position": player.position,
        "overall": int(overalls.get(player.id, 40)),
        "from_team_id": from_team_id,
        "to_team_id": to_team_id,
    }


def _entry_player_id(entry: object) -> int:
    if isinstance(entry, int):
        return int(entry)
    if isinstance(entry, dict):
        raw = entry.get("player_id", entry.get("id"))
        if raw is None:
            raise ValueError("Trade payload player is missing an id.")
        return int(raw)
    raise ValueError("Trade payload player is missing an id.")


def _club_label(team: Team) -> str:
    return f"{team.name} {team.nick_name}".strip()
