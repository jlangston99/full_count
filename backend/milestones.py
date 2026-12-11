"""
FILE GUIDE — player milestones (SIM-235)
========================================
Detects rare game and season achievements (no-hitter, cycle, 300th HR, triple
crown, etc.), persists PlayerMilestone rows with dedupe keys, and emits one
news wire (SimulationResult) per new event.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.enums import MilestoneType
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    League,
    Player,
    PlayerMilestone,
    PlayerSeasonStats,
    SimulationResult,
    Team,
)
from backend.serializers import team_payload

MILESTONE_LABELS: dict[str, str] = {
    MilestoneType.NO_HITTER: "No-hitter",
    MilestoneType.PERFECT_GAME: "Perfect game",
    MilestoneType.CYCLE: "Cycle",
    MilestoneType.THREE_HR_GAME: "Three-homer game",
    MilestoneType.TWENTY_K_GAME: "20-strikeout game",
    MilestoneType.CAREER_300_HR: "300th career home run",
    MilestoneType.CAREER_300_WINS: "300th career win",
    MilestoneType.CAREER_300_K: "300th career strikeout",
    MilestoneType.BATTING_TRIPLE_CROWN: "Batting triple crown",
    MilestoneType.PITCHING_TRIPLE_CROWN: "Pitching triple crown",
}

# Complete-game floor for no-hitter / perfect game credit (9.0 IP).
_COMPLETE_GAME_IP = 8.9
_CAREER_HR_THRESHOLD = 300
_CAREER_WINS_THRESHOLD = 300
_CAREER_K_THRESHOLD = 300


def _game_dedupe_key(*, game_id: int, milestone_type: str, player_id: int) -> str:
    return f"game:{game_id}:{milestone_type}:{player_id}"


def _season_dedupe_key(*, season: int, league_id: int, milestone_type: str, player_id: int) -> str:
    return f"season:{season}:{league_id}:{milestone_type}:{player_id}"


def milestone_payload(
    row: PlayerMilestone,
    *,
    player: Player | None = None,
    team: Team | None = None,
    league: League | None = None,
) -> dict[str, Any]:
    """Serialize one PlayerMilestone for API / player page / news."""
    return {
        "id": row.id,
        "player_id": row.player_id,
        "player_name": player.name if player else None,
        "milestone_type": row.milestone_type,
        "milestone_label": MILESTONE_LABELS.get(row.milestone_type, row.milestone_type),
        "season": row.season,
        "game_id": row.game_id,
        "team_id": row.team_id,
        "team": team_payload(team, league) if team else None,
        "league_id": row.league_id,
        "payload": row.payload or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_player_milestones(db: Session, *, player_id: int) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(PlayerMilestone)
            .where(PlayerMilestone.player_id == player_id)
            .order_by(PlayerMilestone.season.desc(), PlayerMilestone.id.desc())
        ).all()
    )
    return _hydrate_milestone_rows(db, rows)


def list_season_milestones(db: Session, *, season: int) -> list[dict[str, Any]]:
    """All milestones recorded in one world season (for year-in-review)."""
    rows = list(
        db.scalars(
            select(PlayerMilestone)
            .where(PlayerMilestone.season == season)
            .order_by(PlayerMilestone.milestone_type, PlayerMilestone.id)
        ).all()
    )
    return _hydrate_milestone_rows(db, rows)


def _hydrate_milestone_rows(db: Session, rows: list[PlayerMilestone]) -> list[dict[str, Any]]:
    if not rows:
        return []
    player_ids = {row.player_id for row in rows}
    team_ids = {row.team_id for row in rows if row.team_id is not None}
    league_ids = {row.league_id for row in rows if row.league_id is not None}
    players = {
        row.id: row for row in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    }
    teams = {
        row.id: row for row in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    leagues = {
        row.id: row for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    return [
        milestone_payload(
            row,
            player=players.get(row.player_id),
            team=teams.get(row.team_id) if row.team_id else None,
            league=leagues.get(row.league_id) if row.league_id else None,
        )
        for row in rows
    ]


def _announce_milestone(
    db: Session,
    *,
    row: PlayerMilestone,
    player: Player,
    team: Team | None,
    league: League | None = None,
) -> None:
    label = MILESTONE_LABELS.get(row.milestone_type, row.milestone_type)
    team_name = f"{team.name} {team.nick_name}".strip() if team else "Unknown club"
    headline = f"{player.name} records {label.lower()}"
    if row.milestone_type in {
        MilestoneType.BATTING_TRIPLE_CROWN,
        MilestoneType.PITCHING_TRIPLE_CROWN,
    }:
        league_name = league.name if league else "league"
        headline = f"{player.name} wins the {row.season} {league_name} {label.lower()}"
    detail_bits = [team_name, f"Season {row.season}"]
    if row.game_id:
        detail_bits.append(f"Game {row.game_id}")
    detail = " · ".join(detail_bits)
    highlights = [
        {
            "type": "milestone",
            "headline": headline,
            "detail": detail,
            "player_id": player.id,
            "player_name": player.name,
            "team_id": row.team_id,
            "game_id": row.game_id,
            "league_id": row.league_id,
            "milestone_type": row.milestone_type,
            "season": row.season,
        }
    ]
    db.add(
        SimulationResult(
            season=row.season,
            result_type="milestone",
            headline=headline,
            payload={
                "milestone_id": row.id,
                "player_id": player.id,
                "game_id": row.game_id,
                "team_id": row.team_id,
                "league_id": row.league_id,
                "milestone_type": row.milestone_type,
                "highlights": highlights,
                "message": detail,
            },
        )
    )


def _record_milestone(
    db: Session,
    *,
    dedupe_key: str,
    player_id: int,
    milestone_type: str,
    season: int,
    game_id: int | None,
    team_id: int | None,
    league_id: int | None,
    payload: dict[str, Any],
    announce: bool = True,
) -> PlayerMilestone | None:
    existing = db.scalar(select(PlayerMilestone).where(PlayerMilestone.dedupe_key == dedupe_key))
    if existing is not None:
        return None
    row = PlayerMilestone(
        dedupe_key=dedupe_key,
        player_id=player_id,
        milestone_type=milestone_type,
        season=season,
        game_id=game_id,
        team_id=team_id,
        league_id=league_id,
        payload=payload,
    )
    db.add(row)
    db.flush()
    if announce:
        player = db.get(Player, player_id)
        team = db.get(Team, team_id) if team_id else None
        league = db.get(League, league_id) if league_id else None
        if player is not None:
            _announce_milestone(db, row=row, player=player, team=team, league=league)
    return row


def _career_totals(db: Session, *, player_id: int) -> dict[str, int]:
    """
    Career HR / wins / strikeouts for milestone thresholds.

    SIM-298: one grouped load per flush, then dict lookups. The previous
    per-player SUM was the bulk-sim database hot path (thousands of queries
    per league day slate). ``after_flush`` drops the cache so the next check
    sees committed totals — same answers as querying one player at a time
    while autoflush is off.
    """
    cache = db.info.get("sim298_career_cache")
    if cache is None:
        cache = _load_career_cache(db)
        db.info["sim298_career_cache"] = cache
        if not db.info.get("sim298_career_hook"):
            from sqlalchemy import event

            def _drop_career_cache(session, flush_context) -> None:
                session.info.pop("sim298_career_cache", None)

            event.listen(db, "after_flush", _drop_career_cache)
            db.info["sim298_career_hook"] = True
    row = cache.get(int(player_id))
    if row is None:
        row = {"hr": 0, "w": 0, "so": 0}
        cache[int(player_id)] = row
    return row


def _load_career_cache(db: Session) -> dict[int, dict[str, int]]:
    rows = db.execute(
        select(
            PlayerSeasonStats.player_id,
            func.coalesce(func.sum(PlayerSeasonStats.hr), 0),
            func.coalesce(func.sum(PlayerSeasonStats.w), 0),
            func.coalesce(func.sum(PlayerSeasonStats.so), 0),
        ).group_by(PlayerSeasonStats.player_id)
    ).all()
    return {
        int(player_id): {"hr": int(hr or 0), "w": int(wins or 0), "so": int(strikeouts or 0)}
        for player_id, hr, wins, strikeouts in rows
    }


def detect_game_milestones(db: Session, game: Game, *, announce: bool = True) -> list[PlayerMilestone]:
    """
    Scan box scores for a completed game and persist any new v1 milestones.

    Idempotent via dedupe_key — safe to call on replay or bulk apply.
    """
    if game is None or game.status != "final":
        return []

    lines = list(
        db.scalars(select(BoxScoreLinePlayer).where(BoxScoreLinePlayer.game_id == game.id)).all()
    )
    if not lines:
        return []

    batters = [row for row in lines if not row.is_pitcher]
    pitchers = [row for row in lines if row.is_pitcher]
    created: list[PlayerMilestone] = []
    league_id = game.league_id

    for batter in batters:
        singles = max(0, int(batter.h or 0) - int(batter.doubles or 0) - int(batter.triples or 0) - int(batter.hr or 0))
        if singles >= 1 and int(batter.doubles or 0) >= 1 and int(batter.triples or 0) >= 1 and int(batter.hr or 0) >= 1:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.CYCLE, player_id=batter.player_id
                ),
                player_id=batter.player_id,
                milestone_type=MilestoneType.CYCLE,
                season=game.season,
                game_id=game.id,
                team_id=batter.team_id,
                league_id=league_id,
                payload={
                    "h": batter.h,
                    "doubles": batter.doubles,
                    "triples": batter.triples,
                    "hr": batter.hr,
                    "singles": singles,
                },
                announce=announce,
            )
            if row:
                created.append(row)

        if int(batter.hr or 0) >= 3:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.THREE_HR_GAME, player_id=batter.player_id
                ),
                player_id=batter.player_id,
                milestone_type=MilestoneType.THREE_HR_GAME,
                season=game.season,
                game_id=game.id,
                team_id=batter.team_id,
                league_id=league_id,
                payload={"hr": batter.hr},
                announce=announce,
            )
            if row:
                created.append(row)

        career = _career_totals(db, player_id=batter.player_id)
        game_hr = int(batter.hr or 0)
        if game_hr > 0 and career["hr"] >= _CAREER_HR_THRESHOLD and career["hr"] - game_hr < _CAREER_HR_THRESHOLD:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.CAREER_300_HR, player_id=batter.player_id
                ),
                player_id=batter.player_id,
                milestone_type=MilestoneType.CAREER_300_HR,
                season=game.season,
                game_id=game.id,
                team_id=batter.team_id,
                league_id=league_id,
                payload={"career_hr": career["hr"], "game_hr": game_hr},
                announce=announce,
            )
            if row:
                created.append(row)

    for pitcher in pitchers:
        ip = float(pitcher.ip or 0)
        hits = int(pitcher.h or 0)
        walks = int(pitcher.bb or 0)
        strikeouts = int(pitcher.so or 0)
        wins = int(pitcher.w or 0)

        if strikeouts >= 20:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.TWENTY_K_GAME, player_id=pitcher.player_id
                ),
                player_id=pitcher.player_id,
                milestone_type=MilestoneType.TWENTY_K_GAME,
                season=game.season,
                game_id=game.id,
                team_id=pitcher.team_id,
                league_id=league_id,
                payload={"so": strikeouts, "ip": ip},
                announce=announce,
            )
            if row:
                created.append(row)

        if ip >= _COMPLETE_GAME_IP and hits == 0:
            is_perfect = walks == 0
            milestone_type = MilestoneType.PERFECT_GAME if is_perfect else MilestoneType.NO_HITTER
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=milestone_type, player_id=pitcher.player_id
                ),
                player_id=pitcher.player_id,
                milestone_type=milestone_type,
                season=game.season,
                game_id=game.id,
                team_id=pitcher.team_id,
                league_id=league_id,
                payload={"ip": ip, "h": hits, "bb": walks, "so": strikeouts, "gs": pitcher.gs},
                announce=announce,
            )
            if row:
                created.append(row)

        career = _career_totals(db, player_id=pitcher.player_id)
        if wins > 0 and career["w"] >= _CAREER_WINS_THRESHOLD and career["w"] - wins < _CAREER_WINS_THRESHOLD:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.CAREER_300_WINS, player_id=pitcher.player_id
                ),
                player_id=pitcher.player_id,
                milestone_type=MilestoneType.CAREER_300_WINS,
                season=game.season,
                game_id=game.id,
                team_id=pitcher.team_id,
                league_id=league_id,
                payload={"career_w": career["w"], "game_w": wins},
                announce=announce,
            )
            if row:
                created.append(row)

        if strikeouts > 0 and career["so"] >= _CAREER_K_THRESHOLD and career["so"] - strikeouts < _CAREER_K_THRESHOLD:
            row = _record_milestone(
                db,
                dedupe_key=_game_dedupe_key(
                    game_id=game.id, milestone_type=MilestoneType.CAREER_300_K, player_id=pitcher.player_id
                ),
                player_id=pitcher.player_id,
                milestone_type=MilestoneType.CAREER_300_K,
                season=game.season,
                game_id=game.id,
                team_id=pitcher.team_id,
                league_id=league_id,
                payload={"career_so": career["so"], "game_so": strikeouts},
                announce=announce,
            )
            if row:
                created.append(row)

    return created


def detect_season_milestones_for_league(
    db: Session,
    *,
    league_id: int,
    season: int,
    announce: bool = True,
) -> list[PlayerMilestone]:
    """Detect batting/pitching triple crowns for one league season."""
    teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
    team_ids = {team.id for team in teams}
    if not team_ids:
        return []

    stats = list(
        db.scalars(
            select(PlayerSeasonStats).where(
                and_(PlayerSeasonStats.season == season, PlayerSeasonStats.team_id.in_(team_ids))
            )
        ).all()
    )
    if not stats:
        return []

    schedule_games = max((int(row.games or 0) for row in stats), default=0)
    min_pa = max(10, int(schedule_games * 2.0)) if schedule_games else 10
    min_ip = max(5.0, round(schedule_games * 0.5, 1)) if schedule_games else 5.0

    hitters = [row for row in stats if int(row.pa or 0) >= min_pa]
    pitchers = [row for row in stats if float(row.ip or 0) >= min_ip]
    created: list[PlayerMilestone] = []

    if hitters:
        best_avg = max(hitters, key=lambda row: (float(row.avg or 0), int(row.pa or 0)))
        best_hr = max(hitters, key=lambda row: (int(row.hr or 0), float(row.avg or 0)))
        best_rbi = max(hitters, key=lambda row: (int(row.rbi or 0), float(row.avg or 0)))
        if best_avg.player_id == best_hr.player_id == best_rbi.player_id:
            pid = best_avg.player_id
            row = _record_milestone(
                db,
                dedupe_key=_season_dedupe_key(
                    season=season,
                    league_id=league_id,
                    milestone_type=MilestoneType.BATTING_TRIPLE_CROWN,
                    player_id=pid,
                ),
                player_id=pid,
                milestone_type=MilestoneType.BATTING_TRIPLE_CROWN,
                season=season,
                game_id=None,
                team_id=best_avg.team_id,
                league_id=league_id,
                payload={
                    "avg": best_avg.avg,
                    "hr": best_hr.hr,
                    "rbi": best_rbi.rbi,
                    "min_pa": min_pa,
                },
                announce=announce,
            )
            if row:
                created.append(row)

    if pitchers:
        best_w = max(pitchers, key=lambda row: (int(row.w or 0), float(row.ip or 0)))
        # Lower ERA is better; break ties with more IP.
        best_era = min(pitchers, key=lambda row: (float(row.era or 99), -float(row.ip or 0)))
        best_so = max(pitchers, key=lambda row: (int(row.so or 0), float(row.ip or 0)))
        if best_w.player_id == best_era.player_id == best_so.player_id:
            pid = best_w.player_id
            row = _record_milestone(
                db,
                dedupe_key=_season_dedupe_key(
                    season=season,
                    league_id=league_id,
                    milestone_type=MilestoneType.PITCHING_TRIPLE_CROWN,
                    player_id=pid,
                ),
                player_id=pid,
                milestone_type=MilestoneType.PITCHING_TRIPLE_CROWN,
                season=season,
                game_id=None,
                team_id=best_w.team_id,
                league_id=league_id,
                payload={
                    "w": best_w.w,
                    "era": best_era.era,
                    "so": best_so.so,
                    "min_ip": min_ip,
                },
                announce=announce,
            )
            if row:
                created.append(row)

    return created


def detect_season_milestones_for_season(db: Session, season: int, *, announce: bool = True) -> list[int]:
    """Run triple-crown detection for every league with season stats; return league ids touched."""
    league_ids = list(
        db.scalars(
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
    )
    touched: list[int] = []
    for league_id in league_ids:
        if league_id is None:
            continue
        rows = detect_season_milestones_for_league(
            db, league_id=int(league_id), season=season, announce=announce
        )
        if rows:
            touched.append(int(league_id))
    return touched
