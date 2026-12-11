"""
FILE GUIDE — storylines (SIM-238)
=================================
Detects and updates multi-day narrative arcs (pennant race, award chase,
win streak, tournament run), persists Storyline rows with daily recap
paragraphs that cite real games/players, and closes arcs at season or
tournament end.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.enums import StorylineStatus, StorylineType, TournamentStageFormat
from backend.models import (
    Game,
    League,
    Player,
    PlayerSeasonStats,
    Storyline,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
)
from backend.serializers import team_payload
from backend.team_scope import club_team_clause

STORYLINE_TYPE_LABELS: dict[str, str] = {
    StorylineType.PENNANT_RACE: "Pennant race",
    StorylineType.AWARD_CHASE: "Award chase",
    StorylineType.WIN_STREAK: "Win streak",
    StorylineType.TOURNAMENT_RUN: "Tournament run",
}

_PENNANT_GAP_GAMES = 3.0
_PENNANT_MIN_GAMES = 8
_STREAK_OPEN = 5
_STREAK_CLOSE_BELOW = 5
_AWARD_HR_GAP = 3
_AWARD_MIN_AB = 40
_TOURNAMENT_RUN_WINS = 3
_TOURNAMENT_MAX_ACTIVE = 8
_TOURNAMENT_DEEP_ACTIVE = 4
_KNOCKOUT_FORMATS = frozenset(
    {
        TournamentStageFormat.SINGLE_ELIM,
        TournamentStageFormat.DOUBLE_ELIM,
        TournamentStageFormat.TRIPLE_ELIM,
        TournamentStageFormat.BEST_OF_SERIES,
    }
)
_MAX_UPDATES = 40


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _team_label(team: Team | None) -> str:
    if team is None:
        return "Unknown club"
    return f"{team.name} {team.nick_name}".strip()


def _games_behind(leader: Team, challenger: Team) -> float:
    return ((leader.wins - challenger.wins) + (challenger.losses - leader.losses)) / 2.0


def _standings_snapshot(teams: list[Team], *, limit: int = 4) -> list[dict[str, Any]]:
    ordered = sorted(teams, key=lambda t: (-t.wins, t.losses, t.name))
    rows: list[dict[str, Any]] = []
    for index, team in enumerate(ordered[:limit], start=1):
        rows.append(
            {
                "rank": index,
                "team_id": team.id,
                "team_name": _team_label(team),
                "abbreviation": team.abbreviation,
                "wins": team.wins,
                "losses": team.losses,
                "win_pct": round(team.wins / max(team.wins + team.losses, 1), 3),
            }
        )
    return rows


def storyline_payload(row: Storyline, *, include_updates: bool = True) -> dict[str, Any]:
    """Serialize one Storyline for API / Home / entity chips."""
    refs = row.entity_refs or {}
    updates = list(row.updates or []) if include_updates else []
    latest = updates[-1] if updates else None
    return {
        "id": row.id,
        "slot_key": row.slot_key,
        "storyline_type": row.storyline_type,
        "storyline_label": STORYLINE_TYPE_LABELS.get(row.storyline_type, row.storyline_type),
        "season": row.season,
        "status": row.status,
        "title": row.title,
        "entity_refs": refs,
        "latest_update": latest,
        "updates": updates if include_updates else None,
        "update_count": len(row.updates or []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
    }


def storyline_news_items(db: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    """Expose latest active storyline updates as news-feed cards (SIM-238)."""
    rows = list(
        db.scalars(
            select(Storyline)
            .where(Storyline.status == StorylineStatus.ACTIVE)
            .order_by(Storyline.updated_at.desc(), Storyline.id.desc())
            .limit(limit)
        ).all()
    )
    if not rows:
        return []

    team_ids: set[int] = set()
    for row in rows:
        refs = row.entity_refs or {}
        team_id = refs.get("team_id")
        if team_id is not None:
            team_ids.add(int(team_id))
        for tid in refs.get("team_ids") or []:
            if tid is not None:
                team_ids.add(int(tid))
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    items: list[dict[str, Any]] = []
    for row in rows:
        updates = row.updates or []
        if not updates:
            continue
        latest = updates[-1]
        refs = row.entity_refs or {}
        team_id = refs.get("team_id") or ((refs.get("team_ids") or [None])[0])
        team = teams.get(int(team_id)) if team_id is not None else None
        player_ids = latest.get("player_ids") or refs.get("player_ids") or []
        game_ids = latest.get("game_ids") or []
        items.append(
            {
                "id": f"storyline-{row.id}",
                "type": f"storyline_{row.storyline_type}",
                "season": row.season,
                "headline": latest.get("headline") or row.title,
                "detail": latest.get("body"),
                "team": team_payload(team) if team else None,
                "league_id": refs.get("league_id"),
                "tournament_id": refs.get("tournament_id"),
                "player_id": player_ids[0] if player_ids else None,
                "game_id": game_ids[0] if game_ids else None,
                "storyline_id": row.id,
                "storyline_type": row.storyline_type,
                "storyline_label": STORYLINE_TYPE_LABELS.get(row.storyline_type, row.storyline_type),
                "created_at": row.updated_at.isoformat() if row.updated_at else None,
                "_priority": 1,
            }
        )
    return items


def list_storylines(
    db: Session,
    *,
    season: int | None = None,
    status: str | None = StorylineStatus.ACTIVE,
    league_id: int | None = None,
    team_id: int | None = None,
    tournament_id: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Query storylines with optional season/status/entity filters."""
    query = select(Storyline).order_by(Storyline.updated_at.desc(), Storyline.id.desc())
    if season is not None:
        query = query.where(Storyline.season == season)
    if status:
        query = query.where(Storyline.status == status)
    rows = list(db.scalars(query.limit(max(limit * 3, limit))).all())
    payloads = [storyline_payload(row) for row in rows]
    if league_id is not None:
        payloads = [
            p
            for p in payloads
            if (p.get("entity_refs") or {}).get("league_id") == league_id
            or league_id in ((p.get("entity_refs") or {}).get("league_ids") or [])
        ]
    if team_id is not None:
        payloads = [
            p
            for p in payloads
            if team_id in ((p.get("entity_refs") or {}).get("team_ids") or [])
            or (p.get("entity_refs") or {}).get("team_id") == team_id
        ]
    if tournament_id is not None:
        payloads = [
            p for p in payloads if (p.get("entity_refs") or {}).get("tournament_id") == tournament_id
        ]
    return payloads[:limit]


def _get_or_create(
    db: Session,
    *,
    slot_key: str,
    storyline_type: str,
    season: int,
    title: str,
    entity_refs: dict[str, Any],
) -> Storyline:
    row = db.scalar(select(Storyline).where(Storyline.slot_key == slot_key))
    if row is None:
        row = Storyline(
            slot_key=slot_key,
            storyline_type=storyline_type,
            season=season,
            status=StorylineStatus.ACTIVE,
            title=title,
            entity_refs=entity_refs,
            updates=[],
        )
        db.add(row)
        db.flush()
        return row
    if row.status == StorylineStatus.CLOSED:
        # Re-open only for the same season slot when the race heats up again.
        if row.season == season:
            row.status = StorylineStatus.ACTIVE
            row.closed_at = None
    row.title = title
    row.entity_refs = entity_refs
    flag_modified(row, "entity_refs")
    return row


def _append_update(
    row: Storyline,
    *,
    season: int,
    game_date: date | None,
    phase_day: int | None,
    headline: str,
    body: str,
    game_ids: list[int] | None = None,
    player_ids: list[int] | None = None,
    snapshot: dict[str, Any] | None = None,
) -> bool:
    """Append a daily update unless the headline matches the last one (dedupe)."""
    updates = list(row.updates or [])
    if updates and updates[-1].get("headline") == headline and updates[-1].get("body") == body:
        return False
    entry = {
        "season": season,
        "date": game_date.isoformat() if game_date else None,
        "phase_day": phase_day,
        "headline": headline,
        "body": body,
        "game_ids": game_ids or [],
        "player_ids": player_ids or [],
        "snapshot": snapshot or {},
    }
    updates.append(entry)
    if len(updates) > _MAX_UPDATES:
        updates = updates[-_MAX_UPDATES:]
    row.updates = updates
    flag_modified(row, "updates")
    row.updated_at = _now()
    return True


def _close_storyline(row: Storyline, *, closing_body: str | None = None, game_date: date | None = None) -> None:
    if row.status == StorylineStatus.CLOSED:
        return
    if closing_body:
        _append_update(
            row,
            season=row.season,
            game_date=game_date,
            phase_day=None,
            headline=f"{row.title} — closed",
            body=closing_body,
        )
    row.status = StorylineStatus.CLOSED
    row.closed_at = _now()
    row.updated_at = row.closed_at


def close_season_storylines(db: Session, season: int) -> int:
    """Mark all active season-scoped storylines closed (year-end hook)."""
    rows = list(
        db.scalars(
            select(Storyline).where(
                and_(Storyline.season == season, Storyline.status == StorylineStatus.ACTIVE)
            )
        ).all()
    )
    for row in rows:
        _close_storyline(
            row,
            closing_body=f"The {season} season ended, closing this storyline.",
        )
    db.flush()
    return len(rows)


def close_tournament_storylines(db: Session, tournament_id: int) -> int:
    """Close active tournament_run storylines when a cup finishes."""
    rows = list(
        db.scalars(
            select(Storyline).where(
                and_(
                    Storyline.storyline_type == StorylineType.TOURNAMENT_RUN,
                    Storyline.status == StorylineStatus.ACTIVE,
                )
            )
        ).all()
    )
    closed = 0
    for row in rows:
        refs = row.entity_refs or {}
        if refs.get("tournament_id") != tournament_id:
            continue
        tournament_name = refs.get("tournament_name") or "Tournament"
        _close_storyline(
            row,
            closing_body=f"{tournament_name} is complete — this cup run story closes.",
        )
        closed += 1
    db.flush()
    return closed


def _team_current_streak(db: Session, *, team_id: int, season: int) -> tuple[int, list[int]]:
    """Return (streak_length, recent_win_game_ids) for regular-season games."""
    games = list(
        db.scalars(
            select(Game)
            .where(
                and_(
                    Game.season == season,
                    Game.status == "final",
                    Game.game_type == "regular",
                    or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
                )
            )
            .order_by(Game.date.desc(), Game.id.desc())
            .limit(40)
        ).all()
    )
    streak = 0
    win_ids: list[int] = []
    for game in games:
        home_won = game.home_score > game.away_score
        team_won = (game.home_team_id == team_id and home_won) or (
            game.away_team_id == team_id and not home_won
        )
        if team_won:
            streak += 1
            win_ids.append(game.id)
        else:
            break
    return streak, win_ids


def _day_game_ids_for_teams(day_games: list[Game], team_ids: set[int]) -> list[int]:
    return [
        game.id
        for game in day_games
        if game.home_team_id in team_ids or game.away_team_id in team_ids
    ]


def _update_pennant_races(
    db: Session,
    *,
    season: int,
    game_date: date | None,
    phase_day: int | None,
    day_games: list[Game],
) -> list[Storyline]:
    touched: list[Storyline] = []
    leagues = list(db.scalars(select(League)).all())
    for league in leagues:
        teams = list(
            db.scalars(
                select(Team).where(and_(club_team_clause(), Team.league_id == league.id))
            ).all()
        )
        if len(teams) < 2:
            continue
        ordered = sorted(teams, key=lambda t: (-t.wins, t.losses, t.name))
        leader, challenger = ordered[0], ordered[1]
        if leader.wins + leader.losses < _PENNANT_MIN_GAMES:
            continue
        if challenger.wins + challenger.losses < _PENNANT_MIN_GAMES:
            continue
        gap = _games_behind(leader, challenger)
        slot_key = f"pennant_race:{season}:{league.id}"
        existing = db.scalar(select(Storyline).where(Storyline.slot_key == slot_key))
        if gap > _PENNANT_GAP_GAMES:
            if existing and existing.status == StorylineStatus.ACTIVE:
                _close_storyline(
                    existing,
                    closing_body=(
                        f"{_team_label(leader)} opened a {gap:g}-game lead over "
                        f"{_team_label(challenger)} in {league.name}; the pennant race cools."
                    ),
                    game_date=game_date,
                )
                touched.append(existing)
            continue
        title = f"{league.name} pennant race"
        entity_refs = {
            "league_id": league.id,
            "league_name": league.name,
            "team_ids": [leader.id, challenger.id],
            "leader_team_id": leader.id,
            "challenger_team_id": challenger.id,
            "games_behind": gap,
        }
        row = _get_or_create(
            db,
            slot_key=slot_key,
            storyline_type=StorylineType.PENNANT_RACE,
            season=season,
            title=title,
            entity_refs=entity_refs,
        )
        snapshot = {"standings": _standings_snapshot(ordered)}
        game_ids = _day_game_ids_for_teams(day_games, {leader.id, challenger.id})
        if gap == 0:
            headline = f"{league.name}: dead heat atop the table"
            body = (
                f"{_team_label(leader)} and {_team_label(challenger)} are knotted "
                f"at {leader.wins}-{leader.losses}. The {season} {league.name} pennant "
                f"race remains wide open"
                + (f" after games {', '.join(str(g) for g in game_ids)}" if game_ids else "")
                + "."
            )
        else:
            headline = f"{_team_label(leader)} leads {league.name} by {gap:g}"
            body = (
                f"{_team_label(leader)} ({leader.wins}-{leader.losses}) sits {gap:g} games "
                f"ahead of {_team_label(challenger)} ({challenger.wins}-{challenger.losses}) "
                f"in the {season} {league.name} race"
                + (f". Cited games: {', '.join(str(g) for g in game_ids)}" if game_ids else "")
                + "."
            )
        _append_update(
            row,
            season=season,
            game_date=game_date,
            phase_day=phase_day,
            headline=headline,
            body=body,
            game_ids=game_ids,
            snapshot=snapshot,
        )
        touched.append(row)
    return touched


def _update_win_streaks(
    db: Session,
    *,
    season: int,
    game_date: date | None,
    phase_day: int | None,
    day_games: list[Game],
    scan_all_clubs: bool = False,
) -> list[Storyline]:
    touched: list[Storyline] = []
    if scan_all_clubs:
        teams = {
            t.id: t
            for t in db.scalars(select(Team).where(club_team_clause())).all()
        }
    else:
        team_ids = {g.home_team_id for g in day_games} | {g.away_team_id for g in day_games}
        if not team_ids:
            # Still evaluate active streak stories against current results.
            active = list(
                db.scalars(
                    select(Storyline).where(
                        and_(
                            Storyline.season == season,
                            Storyline.storyline_type == StorylineType.WIN_STREAK,
                            Storyline.status == StorylineStatus.ACTIVE,
                        )
                    )
                ).all()
            )
            team_ids = {
                (row.entity_refs or {}).get("team_id")
                for row in active
                if (row.entity_refs or {}).get("team_id")
            }
        teams = {
            t.id: t
            for t in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
        } if team_ids else {}
    for team_id, team in teams.items():
        streak, win_ids = _team_current_streak(db, team_id=team_id, season=season)
        slot_key = f"win_streak:{season}:{team_id}"
        existing = db.scalar(select(Storyline).where(Storyline.slot_key == slot_key))
        if streak < _STREAK_CLOSE_BELOW:
            if existing and existing.status == StorylineStatus.ACTIVE:
                _close_storyline(
                    existing,
                    closing_body=f"{_team_label(team)}'s win streak ended at season day checkpoint.",
                    game_date=game_date,
                )
                touched.append(existing)
            continue
        if streak < _STREAK_OPEN and (existing is None or existing.status != StorylineStatus.ACTIVE):
            continue
        title = f"{_team_label(team)} on a {streak}-game tear"
        entity_refs = {
            "team_id": team_id,
            "team_ids": [team_id],
            "league_id": team.league_id,
            "streak": streak,
        }
        row = _get_or_create(
            db,
            slot_key=slot_key,
            storyline_type=StorylineType.WIN_STREAK,
            season=season,
            title=title,
            entity_refs=entity_refs,
        )
        day_ids = _day_game_ids_for_teams(day_games, {team_id})
        cited = day_ids or win_ids[:3]
        headline = f"{_team_label(team)} extend win streak to {streak}"
        body = (
            f"{_team_label(team)} have won {streak} straight in {season}"
            + (f", most recently in game {cited[0]}" if cited else "")
            + (f" (also: {', '.join(str(g) for g in cited[1:3])})" if len(cited) > 1 else "")
            + "."
        )
        _append_update(
            row,
            season=season,
            game_date=game_date,
            phase_day=phase_day,
            headline=headline,
            body=body,
            game_ids=cited,
            snapshot={"streak": streak, "record": f"{team.wins}-{team.losses}"},
        )
        touched.append(row)
    return touched


def _update_award_chases(
    db: Session,
    *,
    season: int,
    game_date: date | None,
    phase_day: int | None,
) -> list[Storyline]:
    """HR race storylines when top two batters in a league are close."""
    touched: list[Storyline] = []
    leagues = list(db.scalars(select(League)).all())
    for league in leagues:
        teams = list(
            db.scalars(
                select(Team).where(and_(club_team_clause(), Team.league_id == league.id))
            ).all()
        )
        if not teams:
            continue
        team_ids = [t.id for t in teams]
        team_by_id = {t.id: t for t in teams}
        stats = list(
            db.scalars(
                select(PlayerSeasonStats).where(
                    and_(
                        PlayerSeasonStats.season == season,
                        PlayerSeasonStats.team_id.in_(team_ids),
                        PlayerSeasonStats.ab >= _AWARD_MIN_AB,
                    )
                )
            ).all()
        )
        if len(stats) < 2:
            continue
        by_hr = sorted(stats, key=lambda s: (-s.hr, -s.rbi, -s.avg, s.player_id))
        leader, chase = by_hr[0], by_hr[1]
        gap = leader.hr - chase.hr
        slot_key = f"award_chase:hr:{season}:{league.id}"
        existing = db.scalar(select(Storyline).where(Storyline.slot_key == slot_key))
        if gap > _AWARD_HR_GAP or leader.hr < 5:
            if existing and existing.status == StorylineStatus.ACTIVE and gap > _AWARD_HR_GAP:
                players = {
                    p.id: p
                    for p in db.scalars(
                        select(Player).where(Player.id.in_([leader.player_id, chase.player_id]))
                    ).all()
                }
                lead_name = players.get(leader.player_id).name if players.get(leader.player_id) else "Leader"
                _close_storyline(
                    existing,
                    closing_body=f"{lead_name} pulled clear in the {league.name} home-run race.",
                    game_date=game_date,
                )
                touched.append(existing)
            continue
        players = {
            p.id: p
            for p in db.scalars(
                select(Player).where(Player.id.in_([leader.player_id, chase.player_id]))
            ).all()
        }
        lead_player = players.get(leader.player_id)
        chase_player = players.get(chase.player_id)
        if lead_player is None or chase_player is None:
            continue
        lead_team = team_by_id.get(leader.team_id) if leader.team_id else None
        chase_team = team_by_id.get(chase.team_id) if chase.team_id else None
        title = f"{league.name} home-run chase"
        entity_refs = {
            "league_id": league.id,
            "league_name": league.name,
            "metric": "hr",
            "player_ids": [leader.player_id, chase.player_id],
            "team_ids": [tid for tid in [leader.team_id, chase.team_id] if tid],
            "leader_player_id": leader.player_id,
            "challenger_player_id": chase.player_id,
        }
        row = _get_or_create(
            db,
            slot_key=slot_key,
            storyline_type=StorylineType.AWARD_CHASE,
            season=season,
            title=title,
            entity_refs=entity_refs,
        )
        if gap == 0:
            headline = f"{lead_player.name} and {chase_player.name} tied atop HR race"
            body = (
                f"{lead_player.name} ({_team_label(lead_team)}) and {chase_player.name} "
                f"({_team_label(chase_team)}) are locked at {leader.hr} home runs in {season} "
                f"{league.name}."
            )
        else:
            headline = f"{lead_player.name} leads HR race by {gap}"
            body = (
                f"{lead_player.name} ({_team_label(lead_team)}) holds {leader.hr} HR, "
                f"{gap} ahead of {chase_player.name} ({_team_label(chase_team)}) with "
                f"{chase.hr} in the {season} {league.name} chase."
            )
        _append_update(
            row,
            season=season,
            game_date=game_date,
            phase_day=phase_day,
            headline=headline,
            body=body,
            player_ids=[leader.player_id, chase.player_id],
            snapshot={
                "metric": "hr",
                "leaders": [
                    {"player_id": leader.player_id, "name": lead_player.name, "hr": leader.hr},
                    {"player_id": chase.player_id, "name": chase_player.name, "hr": chase.hr},
                ],
            },
        )
        touched.append(row)
    return touched


def update_storylines_after_league_day(
    db: Session,
    *,
    season: int,
    game_date: date | None = None,
    phase_day: int | None = None,
    day_games: list[Game] | None = None,
    scan_all_clubs: bool = False,
) -> list[dict[str, Any]]:
    """Detect/update pennant, streak, and award-chase storylines after a league day.

    ``scan_all_clubs`` is the once-per-bulk-run refresh (SIM-298): streaks are
    recomputed from results for every club, not only teams that played the last day.
    """
    games = day_games or []
    touched: list[Storyline] = []
    touched.extend(
        _update_pennant_races(
            db, season=season, game_date=game_date, phase_day=phase_day, day_games=games
        )
    )
    touched.extend(
        _update_win_streaks(
            db,
            season=season,
            game_date=game_date,
            phase_day=phase_day,
            day_games=games,
            scan_all_clubs=scan_all_clubs,
        )
    )
    touched.extend(
        _update_award_chases(db, season=season, game_date=game_date, phase_day=phase_day)
    )
    db.flush()
    # Deduplicate by id while preserving order.
    seen: set[int] = set()
    payloads: list[dict[str, Any]] = []
    for row in touched:
        if row.id in seen:
            continue
        seen.add(row.id)
        payloads.append(storyline_payload(row, include_updates=False))
    return payloads


def _tournament_active_team_ids(db: Session, tournament_id: int) -> set[int]:
    """Distinct teams still active in any in-progress stage."""
    rows = db.scalars(
        select(TournamentEntry.team_id)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .where(
            and_(
                TournamentEntry.tournament_id == tournament_id,
                TournamentEntry.status == "active",
                TournamentStage.status == "in_progress",
            )
        )
    ).all()
    return {int(team_id) for team_id in rows}


def _team_in_live_knockout_stage(db: Session, *, tournament_id: int, team_id: int) -> bool:
    """True when the team is active in a live knockout stage (not pool play)."""
    entries = list(
        db.scalars(
            select(TournamentEntry)
            .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
            .where(
                and_(
                    TournamentEntry.tournament_id == tournament_id,
                    TournamentEntry.team_id == team_id,
                    TournamentEntry.status == "active",
                    TournamentStage.status == "in_progress",
                )
            )
        ).all()
    )
    if not entries:
        return False
    stage_ids = {entry.stage_id for entry in entries}
    stages = {
        stage.id: stage
        for stage in db.scalars(
            select(TournamentStage).where(TournamentStage.id.in_(stage_ids))
        ).all()
    }
    return any(
        (stages.get(entry.stage_id) and stages[entry.stage_id].format in _KNOCKOUT_FORMATS)
        for entry in entries
    )


def _tournament_team_wins(
    db: Session, *, tournament_id: int, team_id: int
) -> tuple[int, list[int]]:
    """Count final tournament wins and return (wins, recent_win_game_ids)."""
    games = list(
        db.scalars(
            select(Game)
            .where(
                and_(
                    Game.tournament_id == tournament_id,
                    Game.status == "final",
                    or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
                )
            )
            .order_by(Game.date.desc(), Game.id.desc())
        ).all()
    )
    wins = 0
    win_ids: list[int] = []
    for game in games:
        home_won = game.home_score > game.away_score
        if (game.home_team_id == team_id and home_won) or (
            game.away_team_id == team_id and not home_won
        ):
            wins += 1
            win_ids.append(game.id)
    return wins, win_ids


def update_tournament_run_storylines(
    db: Session,
    *,
    tournament: Tournament,
    phase_day: int | None = None,
) -> list[dict[str, Any]]:
    """Open/update cup-run arcs for teams deep in a live knockout bracket."""
    active_team_ids = _tournament_active_team_ids(db, tournament.id)
    if len(active_team_ids) > _TOURNAMENT_MAX_ACTIVE:
        db.flush()
        return []

    team_ids = active_team_ids or {
        row
        for row in db.scalars(
            select(TournamentEntry.team_id).where(TournamentEntry.tournament_id == tournament.id)
        ).all()
    }
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    touched: list[Storyline] = []
    deep_bracket = len(active_team_ids) <= _TOURNAMENT_DEEP_ACTIVE
    for team_id, team in teams.items():
        if team_id not in active_team_ids:
            continue
        if not _team_in_live_knockout_stage(db, tournament_id=tournament.id, team_id=team_id):
            continue
        wins, win_ids = _tournament_team_wins(db, tournament_id=tournament.id, team_id=team_id)
        if wins < _TOURNAMENT_RUN_WINS:
            continue
        if deep_bracket:
            title = f"{_team_label(team)} deep in the bracket"
            headline = f"{_team_label(team)} deep in the {tournament.name} bracket"
        else:
            title = f"{_team_label(team)} still alive in {tournament.name}"
            headline = f"{_team_label(team)} still alive in {tournament.name}"
        entity_refs = {
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "team_id": team.id,
            "team_ids": [team.id],
            "wins": wins,
            "season": tournament.season,
            "active_teams": len(active_team_ids),
        }
        row = _get_or_create(
            db,
            slot_key=f"tournament_run:{tournament.id}:{team.id}",
            storyline_type=StorylineType.TOURNAMENT_RUN,
            season=tournament.season,
            title=title,
            entity_refs=entity_refs,
        )
        body = (
            f"{_team_label(team)} have {wins} wins in {tournament.name} "
            f"({tournament.season}) with {len(active_team_ids)} clubs still alive"
            + (f", including game {win_ids[0]}" if win_ids else "")
            + "."
        )
        _append_update(
            row,
            season=tournament.season,
            game_date=None,
            phase_day=phase_day,
            headline=headline,
            body=body,
            game_ids=win_ids[:3],
            snapshot={"wins": wins, "tournament_status": tournament.status},
        )
        touched.append(row)

    if tournament.status == "complete":
        close_tournament_storylines(db, tournament.id)

    db.flush()
    return [storyline_payload(row, include_updates=False) for row in touched]
