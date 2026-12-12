# =============================================================================
# FILE GUIDE — backend/sim/development_pt.py
# =============================================================================
# What this file does:
#   Aggregates season playing time (PA / IP) for Development 2.0 multipliers.
#   SIM-227 ownership is a parent club, not a farm, so those rows stay major-league PT.
#
# In plain English:
#   More plate appearances and innings → bigger positive skill gains in the
#   offseason. Sitting out mostly stalls growth; overwork can push gains up
#   to a 1.5× cap. Negative aging still applies at full strength.
# =============================================================================

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import PlayerSeasonStats, Team
from backend.sql_chunks import iter_id_chunks


# Full-time benchmarks for the 0.5 … 1.5 multiplier curve.
FULL_SEASON_PA = 500.0
FULL_SEASON_IP = 160.0
MINOR_PT_WEIGHT = 0.7
PT_MULTIPLIER_MIN = 0.5
PT_MULTIPLIER_MAX = 1.5


@dataclass(frozen=True)
class PlayingTimeTotals:
    """Season playing-time inputs for development weighting."""

    season: int
    major_pa: int = 0
    major_ip: float = 0.0
    minor_pa: int = 0
    minor_ip: float = 0.0

    @property
    def total_pa(self) -> int:
        return int(self.major_pa) + int(self.minor_pa)

    @property
    def total_ip(self) -> float:
        return float(self.major_ip) + float(self.minor_ip)


def _is_affiliate_team(team: Team | None) -> bool:
    """Farm playing time. SIM-227 ownership is not a minor-league assignment.

    Owned clubs play real leagues, so their plate appearances stay major-league
    playing time. A farm ticket can branch on ``team`` later.
    """
    if team is None:
        return False
    return False


def aggregate_playing_time(db: Session, player_id: int, season: int) -> PlayingTimeTotals:
    """
    Sum PA/IP for one player in one season, splitting major vs minor when possible.

    Multiple season-stat rows (e.g. a mid-season move) are summed. An owned
    club is not a farm, so those rows count as major-league playing time.
    """
    rows = list(
        db.scalars(
            select(PlayerSeasonStats).where(
                PlayerSeasonStats.player_id == player_id,
                PlayerSeasonStats.season == season,
            )
        ).all()
    )
    if not rows:
        return PlayingTimeTotals(season=season)

    team_ids = {row.team_id for row in rows if row.team_id is not None}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    major_pa = 0
    major_ip = 0.0
    minor_pa = 0
    minor_ip = 0.0
    for row in rows:
        team = teams.get(row.team_id) if row.team_id is not None else None
        pa = int(row.pa or 0)
        ip = float(row.ip or 0.0)
        if _is_affiliate_team(team):
            minor_pa += pa
            minor_ip += ip
        else:
            major_pa += pa
            major_ip += ip

    return PlayingTimeTotals(
        season=season,
        major_pa=major_pa,
        major_ip=major_ip,
        minor_pa=minor_pa,
        minor_ip=minor_ip,
    )


def aggregate_playing_time_by_player(
    db: Session,
    player_ids: list[int] | set[int],
    season: int,
) -> dict[int, PlayingTimeTotals]:
    """Batch version of ``aggregate_playing_time`` for the offseason pass."""
    ids = [int(player_id) for player_id in player_ids]
    totals = {player_id: PlayingTimeTotals(season=season) for player_id in ids}
    if not ids:
        return totals

    rows: list[PlayerSeasonStats] = []
    for chunk in iter_id_chunks(ids):
        rows.extend(
            db.scalars(
                select(PlayerSeasonStats).where(
                    PlayerSeasonStats.season == season,
                    PlayerSeasonStats.player_id.in_(chunk),
                )
            ).all()
        )
    team_ids = {row.team_id for row in rows if row.team_id is not None}
    teams = {
        team.id: team
        for chunk in iter_id_chunks(team_ids)
        for team in db.scalars(select(Team).where(Team.id.in_(chunk))).all()
    } if team_ids else {}

    grouped: dict[int, list[PlayerSeasonStats]] = {player_id: [] for player_id in ids}
    for row in rows:
        grouped.setdefault(row.player_id, []).append(row)

    for player_id, player_rows in grouped.items():
        if not player_rows:
            continue
        major_pa = 0
        major_ip = 0.0
        minor_pa = 0
        minor_ip = 0.0
        for row in player_rows:
            team = teams.get(row.team_id) if row.team_id is not None else None
            pa = int(row.pa or 0)
            ip = float(row.ip or 0.0)
            if _is_affiliate_team(team):
                minor_pa += pa
                minor_ip += ip
            else:
                major_pa += pa
                major_ip += ip
        totals[player_id] = PlayingTimeTotals(
            season=season,
            major_pa=major_pa,
            major_ip=major_ip,
            minor_pa=minor_pa,
            minor_ip=minor_ip,
        )
    return totals


def development_multiplier(pt: PlayingTimeTotals | None) -> float:
    """
    Map playing time to a development weight in [0.5, 1.5].

    Formula (applied to positive skill deltas only):
      usage = major_pa/500 + major_ip/160
              + 0.7 * (minor_pa/500 + minor_ip/160)
      multiplier = clamp(0.5 + usage, 0.5, 1.5)

    Examples: 0 PT → 0.5; ~250 PA → 1.0; ~500 PA → 1.5.
    """
    if pt is None:
        return 1.0
    usage = (
        float(pt.major_pa) / FULL_SEASON_PA
        + float(pt.major_ip) / FULL_SEASON_IP
        + MINOR_PT_WEIGHT
        * (float(pt.minor_pa) / FULL_SEASON_PA + float(pt.minor_ip) / FULL_SEASON_IP)
    )
    return max(PT_MULTIPLIER_MIN, min(PT_MULTIPLIER_MAX, PT_MULTIPLIER_MIN + usage))


def playing_time_summary(pt: PlayingTimeTotals, *, multiplier: float | None = None) -> dict:
    """Serialize PT + multiplier for player API / commissioner UI."""
    mult = development_multiplier(pt) if multiplier is None else float(multiplier)
    return {
        "season": pt.season,
        "pa": pt.total_pa,
        "ip": round(pt.total_ip, 1),
        "major_pa": pt.major_pa,
        "major_ip": round(pt.major_ip, 1),
        "minor_pa": pt.minor_pa,
        "minor_ip": round(pt.minor_ip, 1),
        "development_multiplier": round(mult, 3),
    }
