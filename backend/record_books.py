"""
FILE GUIDE — league / tournament record books (SIM-236)
=======================================================
Maintains current single-season and career holders per league (and tournament
class), detects breaks at season/tournament end, and emits news wire notes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import (
    League,
    Player,
    PlayerSeasonStats,
    PlayerTournamentStats,
    RecordBookEntry,
    RecordBreakEvent,
    SimulationResult,
    Team,
    TeamSeasonHistory,
    Tournament,
)
from backend.serializers import team_payload
from backend.stats_metrics import (
    AggregatedPlayerStats,
    batting_woba,
    pitching_k9,
)

SCOPE_SEASON = "season"
SCOPE_CAREER = "career"

# Qualifying floors so rate-stat records are not won by tiny samples.
_SEASON_MIN_PA = 100
_SEASON_MIN_IP = 50.0
_CAREER_MIN_PA = 500
_CAREER_MIN_IP = 200.0


@dataclass(frozen=True)
class RecordDef:
    key: str
    label: str
    category: str  # batting | pitching
    kind: str  # count | rate
    higher_is_better: bool = True
    format: str = "int"  # int | avg | era | rate
    getter: Callable[[Any], float] | None = None


def _attr(name: str) -> Callable[[Any], float]:
    def _read(row: Any) -> float:
        return float(getattr(row, name, 0) or 0)

    return _read


def _woba(row: Any) -> float:
    return float(batting_woba(row) or 0)


def _k9(row: Any) -> float:
    return float(pitching_k9(int(getattr(row, "so", 0) or 0), float(getattr(row, "ip", 0) or 0)) or 0)


RECORD_DEFS: tuple[RecordDef, ...] = (
    # Batting (~15)
    RecordDef("hr", "Home runs", "batting", "count", getter=_attr("hr")),
    RecordDef("hits", "Hits", "batting", "count", getter=_attr("hits")),
    RecordDef("doubles", "Doubles", "batting", "count", getter=_attr("doubles")),
    RecordDef("triples", "Triples", "batting", "count", getter=_attr("triples")),
    RecordDef("rbi", "RBI", "batting", "count", getter=_attr("rbi")),
    RecordDef("runs", "Runs", "batting", "count", getter=_attr("runs")),
    RecordDef("bb", "Walks", "batting", "count", getter=_attr("bb")),
    RecordDef("sb", "Stolen bases", "batting", "count", getter=_attr("sb")),
    RecordDef("pa", "Plate appearances", "batting", "count", getter=_attr("pa")),
    RecordDef("avg", "Batting average", "batting", "rate", format="avg", getter=_attr("avg")),
    RecordDef("obp", "On-base percentage", "batting", "rate", format="avg", getter=_attr("obp")),
    RecordDef("slg", "Slugging percentage", "batting", "rate", format="avg", getter=_attr("slg")),
    RecordDef("ops", "OPS", "batting", "rate", format="avg", getter=_attr("ops")),
    RecordDef("ops_plus", "OPS+", "batting", "rate", format="int", getter=_attr("ops_plus")),
    RecordDef("woba", "wOBA", "batting", "rate", format="avg", getter=_woba),
    # Pitching (~10)
    RecordDef("w", "Wins", "pitching", "count", getter=_attr("w")),
    RecordDef("so", "Strikeouts", "pitching", "count", getter=_attr("so")),
    RecordDef("sv", "Saves", "pitching", "count", getter=_attr("sv")),
    RecordDef("ip", "Innings pitched", "pitching", "count", format="era", getter=_attr("ip")),
    RecordDef("cg", "Complete games", "pitching", "count", getter=_attr("cg")),
    RecordDef("sho", "Shutouts", "pitching", "count", getter=_attr("sho")),
    RecordDef("era", "ERA", "pitching", "rate", higher_is_better=False, format="era", getter=_attr("era")),
    RecordDef("whip", "WHIP", "pitching", "rate", higher_is_better=False, format="era", getter=_attr("whip")),
    RecordDef("era_plus", "ERA+", "pitching", "rate", format="int", getter=_attr("era_plus")),
    RecordDef("k9", "K/9", "pitching", "rate", format="era", getter=_k9),
)

RECORD_DEF_BY_KEY = {row.key: row for row in RECORD_DEFS}


def league_book_key(league_id: int) -> str:
    return f"league:{int(league_id)}"


def tournament_book_key(tournament_class: str) -> str:
    return f"tournament:{tournament_class.strip()}"


def _qualifies(row: Any, record: RecordDef, *, scope: str) -> bool:
    if record.kind != "rate":
        return True
    pa = int(getattr(row, "pa", 0) or 0)
    ip = float(getattr(row, "ip", 0) or 0)
    if record.category == "batting":
        return pa >= (_CAREER_MIN_PA if scope == SCOPE_CAREER else _SEASON_MIN_PA)
    return ip >= (_CAREER_MIN_IP if scope == SCOPE_CAREER else _SEASON_MIN_IP)


def _is_better(candidate: float, current: float | None, *, higher_is_better: bool) -> bool:
    if current is None:
        return True
    if higher_is_better:
        return candidate > current
    return candidate < current and candidate > 0


def _holder_snapshot(
    *,
    player_id: int | None,
    player_name: str | None,
    value: float,
    season_set: int | None,
    team_id: int | None,
) -> dict[str, Any]:
    if player_id is None:
        return {}
    return {
        "player_id": player_id,
        "player_name": player_name,
        "value": value,
        "season_set": season_set,
        "team_id": team_id,
    }


def _load_league_season_rows(
    db: Session, *, league_id: int, season: int | None = None
) -> list[tuple[PlayerSeasonStats, Player, int]]:
    """Return (stats, player, season) rows attributed to this league.

    Prefer TeamSeasonHistory for the (team, season) league; fall back to the
    team's current league_id when no history row exists for that season.
    """
    history_pairs = {
        (row.team_id, row.season)
        for row in db.scalars(
            select(TeamSeasonHistory).where(TeamSeasonHistory.league_id == league_id)
        ).all()
    }
    # Seasons where a team has history in some other league — do not credit live membership.
    other_history_pairs = {
        (row.team_id, row.season)
        for row in db.scalars(
            select(TeamSeasonHistory).where(
                and_(
                    TeamSeasonHistory.league_id.is_not(None),
                    TeamSeasonHistory.league_id != league_id,
                )
            )
        ).all()
    }
    live_team_ids = {
        team_id for team_id in db.scalars(select(Team.id).where(Team.league_id == league_id)).all()
    }
    query = (
        select(PlayerSeasonStats, Player)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(PlayerSeasonStats.team_id.is_not(None))
    )
    if season is not None:
        query = query.where(PlayerSeasonStats.season == season)
    rows: list[tuple[PlayerSeasonStats, Player, int]] = []
    for stats_row, player in db.execute(query).all():
        team_id = int(stats_row.team_id)
        row_season = int(stats_row.season)
        if (team_id, row_season) in history_pairs:
            rows.append((stats_row, player, row_season))
        elif (team_id, row_season) not in other_history_pairs and team_id in live_team_ids:
            rows.append((stats_row, player, row_season))
    return rows


def _best_season_candidate(
    rows: list[tuple[Any, Player, int]],
    record: RecordDef,
) -> tuple[Any, Player, int, float] | None:
    best: tuple[Any, Player, int, float] | None = None
    for stats_row, player, season in rows:
        if not _qualifies(stats_row, record, scope=SCOPE_SEASON):
            continue
        value = float(record.getter(stats_row) if record.getter else 0)
        if value <= 0 and record.higher_is_better:
            continue
        if best is None or _is_better(value, best[3], higher_is_better=record.higher_is_better):
            best = (stats_row, player, season, value)
    return best


def _career_bags_from_season_rows(
    rows: list[tuple[Any, Player, int]],
) -> dict[int, tuple[AggregatedPlayerStats, Player, int]]:
    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}
    last_season: dict[int, int] = {}
    for stats_row, player, season in rows:
        bag = bags.get(player.id)
        if bag is None:
            bag = AggregatedPlayerStats()
            bags[player.id] = bag
            players[player.id] = player
        bag.absorb(stats_row, season=season)
        last_season[player.id] = max(last_season.get(player.id, 0), season)
    out: dict[int, tuple[AggregatedPlayerStats, Player, int]] = {}
    for player_id, bag in bags.items():
        bag.finalize()
        out[player_id] = (bag, players[player_id], last_season[player_id])
    return out


def _best_career_candidate(
    bags: dict[int, tuple[AggregatedPlayerStats, Player, int]],
    record: RecordDef,
) -> tuple[AggregatedPlayerStats, Player, int, float] | None:
    best: tuple[AggregatedPlayerStats, Player, int, float] | None = None
    for bag, player, season in bags.values():
        if not _qualifies(bag, record, scope=SCOPE_CAREER):
            continue
        value = float(record.getter(bag) if record.getter else 0)
        if value <= 0 and record.higher_is_better:
            continue
        if best is None or _is_better(value, best[3], higher_is_better=record.higher_is_better):
            best = (bag, player, season, value)
    return best


def _announce_break(
    db: Session,
    *,
    event: RecordBreakEvent,
    player: Player,
    league: League | None,
    tournament_class: str,
) -> None:
    record = RECORD_DEF_BY_KEY.get(event.record_key)
    label = record.label if record else event.record_key
    scope_label = "career" if event.scope == SCOPE_CAREER else "single-season"
    context = league.name if league else (tournament_class or "record book")
    prev = event.previous_holder or {}
    if prev.get("player_name"):
        detail = (
            f"Breaks {prev['player_name']}'s mark of {prev.get('value')} "
            f"({prev.get('season_set') or 'prior'})"
        )
    else:
        detail = f"First recorded {scope_label} {label.lower()} mark"
    headline = f"{player.name} sets {context} {scope_label} {label.lower()} record"
    event.headline = headline[:255]
    db.add(
        SimulationResult(
            season=event.season,
            result_type="record_break",
            headline=headline[:255],
            payload={
                "record_break_event_id": None,
                "book_key": event.book_key,
                "league_id": event.league_id,
                "tournament_class": tournament_class,
                "record_key": event.record_key,
                "scope": event.scope,
                "player_id": player.id,
                "player_name": player.name,
                "team_id": event.team_id,
                "new_value": event.new_value,
                "previous_holder": prev,
                "highlights": [
                    {
                        "type": "record_break",
                        "headline": headline,
                        "detail": detail,
                        "player_id": player.id,
                        "player_name": player.name,
                        "team_id": event.team_id,
                        "league_id": event.league_id,
                        "record_key": event.record_key,
                        "scope": event.scope,
                        "season": event.season,
                    }
                ],
                "message": detail,
            },
        )
    )


def _apply_candidate(
    db: Session,
    *,
    book_key: str,
    league_id: int | None,
    tournament_class: str,
    record: RecordDef,
    scope: str,
    player: Player,
    team_id: int | None,
    value: float,
    season_set: int,
    announce_season: int,
    league: League | None,
) -> RecordBreakEvent | None:
    entry = db.scalar(
        select(RecordBookEntry).where(
            and_(
                RecordBookEntry.book_key == book_key,
                RecordBookEntry.record_key == record.key,
                RecordBookEntry.scope == scope,
            )
        )
    )
    if entry is not None and not _is_better(value, float(entry.value), higher_is_better=record.higher_is_better):
        return None
    if entry is not None and entry.holder_player_id == player.id and float(entry.value) == float(value):
        return None

    previous = {}
    if entry is not None and entry.holder_player_id is not None:
        prev_player = db.get(Player, entry.holder_player_id)
        previous = _holder_snapshot(
            player_id=entry.holder_player_id,
            player_name=prev_player.name if prev_player else None,
            value=float(entry.value),
            season_set=entry.season_set,
            team_id=entry.team_id,
        )

    if entry is None:
        entry = RecordBookEntry(
            book_key=book_key,
            league_id=league_id,
            tournament_class=tournament_class,
            record_key=record.key,
            scope=scope,
        )
        db.add(entry)

    entry.holder_player_id = player.id
    entry.team_id = team_id
    entry.value = value
    entry.season_set = season_set
    entry.previous_holder = previous
    entry.last_broken_season = announce_season
    entry.updated_at = datetime.now(timezone.utc)

    event = RecordBreakEvent(
        book_key=book_key,
        league_id=league_id,
        tournament_class=tournament_class,
        record_key=record.key,
        scope=scope,
        season=announce_season,
        player_id=player.id,
        team_id=team_id,
        new_value=value,
        previous_holder=previous,
        headline="",
    )
    db.add(event)
    db.flush()
    _announce_break(
        db,
        event=event,
        player=player,
        league=league,
        tournament_class=tournament_class,
    )
    return event


def update_league_record_book(db: Session, *, league_id: int, season: int) -> dict[str, Any]:
    """Recompute season + career holders for one league after a completed season."""
    league = db.get(League, league_id)
    if league is None:
        return {"league_id": league_id, "breaks": 0}

    book_key = league_book_key(league_id)
    all_rows = _load_league_season_rows(db, league_id=league_id)
    season_rows = [(s, p, yr) for s, p, yr in all_rows if yr == season]
    career_bags = _career_bags_from_season_rows(all_rows)

    breaks: list[dict[str, Any]] = []
    for record in RECORD_DEFS:
        all_time_season_best = _best_season_candidate(all_rows, record)
        if all_time_season_best is not None:
            stats_row, player, yr, value = all_time_season_best
            existing = db.scalar(
                select(RecordBookEntry).where(
                    and_(
                        RecordBookEntry.book_key == book_key,
                        RecordBookEntry.record_key == record.key,
                        RecordBookEntry.scope == SCOPE_SEASON,
                    )
                )
            )
            is_new = existing is None or _is_better(
                value, float(existing.value), higher_is_better=record.higher_is_better
            )
            if is_new and yr == season:
                event = _apply_candidate(
                    db,
                    book_key=book_key,
                    league_id=league_id,
                    tournament_class="",
                    record=record,
                    scope=SCOPE_SEASON,
                    player=player,
                    team_id=getattr(stats_row, "team_id", None),
                    value=value,
                    season_set=yr,
                    announce_season=season,
                    league=league,
                )
                if event:
                    breaks.append(
                        {"record_key": record.key, "scope": SCOPE_SEASON, "player_id": player.id}
                    )
            elif is_new:
                _apply_candidate_silent(
                    db,
                    book_key=book_key,
                    league_id=league_id,
                    tournament_class="",
                    record=record,
                    scope=SCOPE_SEASON,
                    player=player,
                    team_id=getattr(stats_row, "team_id", None),
                    value=value,
                    season_set=yr,
                )

        career_best = _best_career_candidate(career_bags, record)
        if career_best is not None:
            bag, player, yr, value = career_best
            existing = db.scalar(
                select(RecordBookEntry).where(
                    and_(
                        RecordBookEntry.book_key == book_key,
                        RecordBookEntry.record_key == record.key,
                        RecordBookEntry.scope == SCOPE_CAREER,
                    )
                )
            )
            is_new = existing is None or _is_better(
                value, float(existing.value), higher_is_better=record.higher_is_better
            )
            played_this_season = any(p.id == player.id for _, p, _ in season_rows)
            if is_new and played_this_season:
                event = _apply_candidate(
                    db,
                    book_key=book_key,
                    league_id=league_id,
                    tournament_class="",
                    record=record,
                    scope=SCOPE_CAREER,
                    player=player,
                    team_id=bag.team_id,
                    value=value,
                    season_set=yr,
                    announce_season=season,
                    league=league,
                )
                if event:
                    breaks.append(
                        {"record_key": record.key, "scope": SCOPE_CAREER, "player_id": player.id}
                    )
            elif is_new:
                _apply_candidate_silent(
                    db,
                    book_key=book_key,
                    league_id=league_id,
                    tournament_class="",
                    record=record,
                    scope=SCOPE_CAREER,
                    player=player,
                    team_id=bag.team_id,
                    value=value,
                    season_set=yr,
                )

    return {"league_id": league_id, "breaks": len(breaks), "break_details": breaks}


def _apply_candidate_silent(
    db: Session,
    *,
    book_key: str,
    league_id: int | None,
    tournament_class: str,
    record: RecordDef,
    scope: str,
    player: Player,
    team_id: int | None,
    value: float,
    season_set: int,
) -> None:
    entry = db.scalar(
        select(RecordBookEntry).where(
            and_(
                RecordBookEntry.book_key == book_key,
                RecordBookEntry.record_key == record.key,
                RecordBookEntry.scope == scope,
            )
        )
    )
    previous = {}
    if entry is not None and entry.holder_player_id is not None:
        prev_player = db.get(Player, entry.holder_player_id)
        previous = _holder_snapshot(
            player_id=entry.holder_player_id,
            player_name=prev_player.name if prev_player else None,
            value=float(entry.value),
            season_set=entry.season_set,
            team_id=entry.team_id,
        )
    if entry is None:
        entry = RecordBookEntry(
            book_key=book_key,
            league_id=league_id,
            tournament_class=tournament_class,
            record_key=record.key,
            scope=scope,
        )
        db.add(entry)
    entry.holder_player_id = player.id
    entry.team_id = team_id
    entry.value = value
    entry.season_set = season_set
    entry.previous_holder = previous
    entry.updated_at = datetime.now(timezone.utc)


def update_league_record_books_for_season(db: Session, season: int) -> list[int]:
    """Update record books for every league that has season stats this year."""
    league_ids = sorted(
        {
            league_id
            for league_id in db.scalars(
                select(Team.league_id)
                .join(PlayerSeasonStats, PlayerSeasonStats.team_id == Team.id)
                .where(
                    and_(
                        PlayerSeasonStats.season == season,
                        Team.league_id.is_not(None),
                    )
                )
                .distinct()
            ).all()
            if league_id is not None
        }
        | {
            league_id
            for league_id in db.scalars(
                select(TeamSeasonHistory.league_id).where(
                    and_(
                        TeamSeasonHistory.season == season,
                        TeamSeasonHistory.league_id.is_not(None),
                    )
                ).distinct()
            ).all()
            if league_id is not None
        }
    )
    updated: list[int] = []
    for league_id in league_ids:
        update_league_record_book(db, league_id=league_id, season=season)
        updated.append(league_id)
    return updated


def update_tournament_record_book(db: Session, tournament_id: int) -> dict[str, Any]:
    """Recompute holders for one tournament edition's class (by name)."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        return {"tournament_id": tournament_id, "breaks": 0}
    tournament_class = (tournament.name or tournament.abbreviation or f"Tournament {tournament.id}").strip()
    book_key = tournament_book_key(tournament_class)

    # All editions sharing this name (tournament class).
    class_ids = [
        row.id
        for row in db.scalars(select(Tournament).where(Tournament.name == tournament.name)).all()
    ]
    query = (
        select(PlayerTournamentStats, Player)
        .join(Player, Player.id == PlayerTournamentStats.player_id)
        .where(PlayerTournamentStats.tournament_id.in_(class_ids))
    )
    all_rows: list[tuple[PlayerTournamentStats, Player, int]] = [
        (stats_row, player, int(stats_row.season))
        for stats_row, player in db.execute(query).all()
    ]
    season_rows = [
        (s, p, yr) for s, p, yr in all_rows if s.tournament_id == tournament_id
    ]
    career_bags = _career_bags_from_season_rows(all_rows)

    breaks: list[dict[str, Any]] = []
    for record in RECORD_DEFS:
        all_time_season_best = _best_season_candidate(all_rows, record)
        if all_time_season_best is not None:
            stats_row, player, yr, value = all_time_season_best
            season_best = _best_season_candidate(season_rows, record)
            is_this_edition = (
                season_best is not None
                and season_best[3] == value
                and season_best[1].id == player.id
            )
            existing = db.scalar(
                select(RecordBookEntry).where(
                    and_(
                        RecordBookEntry.book_key == book_key,
                        RecordBookEntry.record_key == record.key,
                        RecordBookEntry.scope == SCOPE_SEASON,
                    )
                )
            )
            is_new = existing is None or _is_better(
                value, float(existing.value), higher_is_better=record.higher_is_better
            )
            if is_new and is_this_edition:
                event = _apply_candidate(
                    db,
                    book_key=book_key,
                    league_id=tournament.league_id,
                    tournament_class=tournament_class,
                    record=record,
                    scope=SCOPE_SEASON,
                    player=player,
                    team_id=getattr(stats_row, "team_id", None),
                    value=value,
                    season_set=yr,
                    announce_season=int(tournament.season),
                    league=None,
                )
                if event:
                    breaks.append({"record_key": record.key, "scope": SCOPE_SEASON})
            elif is_new:
                _apply_candidate_silent(
                    db,
                    book_key=book_key,
                    league_id=tournament.league_id,
                    tournament_class=tournament_class,
                    record=record,
                    scope=SCOPE_SEASON,
                    player=player,
                    team_id=getattr(stats_row, "team_id", None),
                    value=value,
                    season_set=yr,
                )

        career_best = _best_career_candidate(career_bags, record)
        if career_best is not None:
            bag, player, yr, value = career_best
            existing = db.scalar(
                select(RecordBookEntry).where(
                    and_(
                        RecordBookEntry.book_key == book_key,
                        RecordBookEntry.record_key == record.key,
                        RecordBookEntry.scope == SCOPE_CAREER,
                    )
                )
            )
            is_new = existing is None or _is_better(
                value, float(existing.value), higher_is_better=record.higher_is_better
            )
            played_this = any(p.id == player.id for _, p, _ in season_rows)
            if is_new and played_this:
                event = _apply_candidate(
                    db,
                    book_key=book_key,
                    league_id=tournament.league_id,
                    tournament_class=tournament_class,
                    record=record,
                    scope=SCOPE_CAREER,
                    player=player,
                    team_id=bag.team_id,
                    value=value,
                    season_set=yr,
                    announce_season=int(tournament.season),
                    league=None,
                )
                if event:
                    breaks.append({"record_key": record.key, "scope": SCOPE_CAREER})
            elif is_new:
                _apply_candidate_silent(
                    db,
                    book_key=book_key,
                    league_id=tournament.league_id,
                    tournament_class=tournament_class,
                    record=record,
                    scope=SCOPE_CAREER,
                    player=player,
                    team_id=bag.team_id,
                    value=value,
                    season_set=yr,
                )

    return {
        "tournament_id": tournament_id,
        "tournament_class": tournament_class,
        "breaks": len(breaks),
        "break_details": breaks,
    }


def _format_value(value: float, record: RecordDef) -> str | float | int:
    if record.format == "avg":
        return round(value, 3)
    if record.format == "era":
        return round(value, 2)
    if record.format == "int":
        return int(round(value))
    return value


def _entry_payload(
    db: Session,
    entry: RecordBookEntry,
    *,
    recent_break: RecordBreakEvent | None = None,
) -> dict[str, Any]:
    record = RECORD_DEF_BY_KEY.get(entry.record_key)
    player = db.get(Player, entry.holder_player_id) if entry.holder_player_id else None
    team = db.get(Team, entry.team_id) if entry.team_id else None
    league = db.get(League, team.league_id) if team and team.league_id else None
    return {
        "record_key": entry.record_key,
        "label": record.label if record else entry.record_key,
        "category": record.category if record else "other",
        "scope": entry.scope,
        "format": record.format if record else "int",
        "higher_is_better": record.higher_is_better if record else True,
        "value": _format_value(float(entry.value), record) if record else entry.value,
        "raw_value": float(entry.value),
        "season_set": entry.season_set,
        "holder_player_id": entry.holder_player_id,
        "holder_player_name": player.name if player else None,
        "team_id": entry.team_id,
        "team": team_payload(team, league) if team else None,
        "previous_holder": entry.previous_holder or {},
        "last_broken_season": entry.last_broken_season,
        "recent_break": (
            {
                "id": recent_break.id,
                "season": recent_break.season,
                "headline": recent_break.headline,
                "new_value": recent_break.new_value,
                "previous_holder": recent_break.previous_holder or {},
            }
            if recent_break
            else None
        ),
    }


def get_league_record_book(
    db: Session,
    *,
    league_id: int,
    scope: str | None = None,
    from_season: int | None = None,
    to_season: int | None = None,
) -> dict[str, Any]:
    league = db.get(League, league_id)
    if league is None:
        return {}
    book_key = league_book_key(league_id)
    # Lazy backfill when book is empty but stats exist.
    if db.scalar(select(RecordBookEntry.id).where(RecordBookEntry.book_key == book_key)) is None:
        seasons = [
            s
            for s in db.scalars(
                select(PlayerSeasonStats.season)
                .join(Team, Team.id == PlayerSeasonStats.team_id)
                .where(Team.league_id == league_id)
                .distinct()
            ).all()
            if s is not None
        ]
        if seasons:
            update_league_record_book(db, league_id=league_id, season=max(seasons))
            db.info["pending_record_book_backfill"] = True

    query = select(RecordBookEntry).where(RecordBookEntry.book_key == book_key)
    if scope in {SCOPE_SEASON, SCOPE_CAREER}:
        query = query.where(RecordBookEntry.scope == scope)
    entries = list(db.scalars(query.order_by(RecordBookEntry.scope, RecordBookEntry.record_key)).all())

    # Era filter: keep entries whose season_set falls in range (career uses last season touched).
    if from_season is not None or to_season is not None:
        filtered: list[RecordBookEntry] = []
        for entry in entries:
            yr = entry.season_set
            if yr is None:
                continue
            if from_season is not None and yr < from_season:
                continue
            if to_season is not None and yr > to_season:
                continue
            filtered.append(entry)
        entries = filtered

    break_query = (
        select(RecordBreakEvent)
        .where(RecordBreakEvent.book_key == book_key)
        .order_by(RecordBreakEvent.season.desc(), RecordBreakEvent.id.desc())
        .limit(40)
    )
    if from_season is not None:
        break_query = break_query.where(RecordBreakEvent.season >= from_season)
    if to_season is not None:
        break_query = break_query.where(RecordBreakEvent.season <= to_season)
    recent_breaks = list(db.scalars(break_query).all())
    latest_by_slot = {}
    for event in recent_breaks:
        slot = (event.record_key, event.scope)
        if slot not in latest_by_slot:
            latest_by_slot[slot] = event

    records = [
        _entry_payload(db, entry, recent_break=latest_by_slot.get((entry.record_key, entry.scope)))
        for entry in entries
    ]
    return {
        "league_id": league_id,
        "league_name": league.name,
        "book_key": book_key,
        "competition": "league",
        "scope": scope,
        "from_season": from_season,
        "to_season": to_season,
        "record_defs": [
            {
                "key": row.key,
                "label": row.label,
                "category": row.category,
                "kind": row.kind,
                "higher_is_better": row.higher_is_better,
                "format": row.format,
            }
            for row in RECORD_DEFS
        ],
        "records": records,
        "recent_breaks": [
            {
                "id": event.id,
                "record_key": event.record_key,
                "label": RECORD_DEF_BY_KEY[event.record_key].label
                if event.record_key in RECORD_DEF_BY_KEY
                else event.record_key,
                "scope": event.scope,
                "season": event.season,
                "player_id": event.player_id,
                "headline": event.headline,
                "new_value": event.new_value,
                "previous_holder": event.previous_holder or {},
            }
            for event in recent_breaks
        ],
    }


def get_tournament_record_book(
    db: Session,
    *,
    tournament_class: str,
    scope: str | None = None,
    from_season: int | None = None,
    to_season: int | None = None,
) -> dict[str, Any]:
    tournament_class = tournament_class.strip()
    book_key = tournament_book_key(tournament_class)
    query = select(RecordBookEntry).where(RecordBookEntry.book_key == book_key)
    if scope in {SCOPE_SEASON, SCOPE_CAREER}:
        query = query.where(RecordBookEntry.scope == scope)
    entries = list(db.scalars(query.order_by(RecordBookEntry.scope, RecordBookEntry.record_key)).all())
    if from_season is not None or to_season is not None:
        entries = [
            entry
            for entry in entries
            if entry.season_set is not None
            and (from_season is None or entry.season_set >= from_season)
            and (to_season is None or entry.season_set <= to_season)
        ]
    break_query = (
        select(RecordBreakEvent)
        .where(RecordBreakEvent.book_key == book_key)
        .order_by(RecordBreakEvent.season.desc(), RecordBreakEvent.id.desc())
        .limit(40)
    )
    recent_breaks = list(db.scalars(break_query).all())
    latest_by_slot = {}
    for event in recent_breaks:
        slot = (event.record_key, event.scope)
        if slot not in latest_by_slot:
            latest_by_slot[slot] = event
    return {
        "tournament_class": tournament_class,
        "book_key": book_key,
        "competition": "tournament",
        "scope": scope,
        "from_season": from_season,
        "to_season": to_season,
        "records": [
            _entry_payload(db, entry, recent_break=latest_by_slot.get((entry.record_key, entry.scope)))
            for entry in entries
        ],
        "recent_breaks": [
            {
                "id": event.id,
                "record_key": event.record_key,
                "label": RECORD_DEF_BY_KEY[event.record_key].label
                if event.record_key in RECORD_DEF_BY_KEY
                else event.record_key,
                "scope": event.scope,
                "season": event.season,
                "player_id": event.player_id,
                "headline": event.headline,
                "new_value": event.new_value,
                "previous_holder": event.previous_holder or {},
            }
            for event in recent_breaks
        ],
    }
