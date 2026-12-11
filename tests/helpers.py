"""FILE GUIDE
This file provides small cleanup helpers used by other tests. The main job
is to remove leftover national-team records that some international-tournament
tests create, so later tests start from a clean club-team list.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from backend.database import SessionLocal
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    GameLog,
    League,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    QualifierSpot,
    RelegationPlayoff,
    Team,
    TeamSeasonHistory,
    TournamentEntry,
    TournamentGame,
)


# ---------------------------------------------------------------------------
# National-team cleanup
# ---------------------------------------------------------------------------

def remove_orphan_national_teams() -> None:
    """Delete national teams (and FK dependents) that have no league."""
    db = SessionLocal()
    try:
        # Plain: find teams that represent countries, not pro clubs
        national_teams = list(db.scalars(select(Team).where(Team.league_id.is_(None))).all())
        if not national_teams:
            return
        team_ids = {team.id for team in national_teams}

        # Clear nullable FKs that point at these teams.
        for league in db.scalars(select(League).where(League.current_leader_team_id.in_(team_ids))).all():
            league.current_leader_team_id = None
        for spot in db.scalars(select(QualifierSpot).where(QualifierSpot.assigned_team_id.in_(team_ids))).all():
            spot.assigned_team_id = None

        # Plain: remove any tournament slots tied to those national teams
        db.query(TournamentEntry).filter(TournamentEntry.team_id.in_(team_ids)).delete(synchronize_session=False)

        game_ids = set(
            db.scalars(
                select(Game.id).where(or_(Game.home_team_id.in_(team_ids), Game.away_team_id.in_(team_ids)))
            ).all()
        )
        if game_ids:
            db.query(TournamentGame).filter(TournamentGame.game_id.in_(game_ids)).delete(synchronize_session=False)
            db.query(GameLog).filter(GameLog.game_id.in_(game_ids)).delete(synchronize_session=False)
            db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id.in_(game_ids)).delete(
                synchronize_session=False
            )
            db.query(Game).filter(Game.id.in_(game_ids)).delete(synchronize_session=False)

        db.query(TournamentGame).filter(
            or_(TournamentGame.home_team_id.in_(team_ids), TournamentGame.away_team_id.in_(team_ids))
        ).delete(synchronize_session=False)
        db.query(RelegationPlayoff).filter(
            or_(
                RelegationPlayoff.home_team_id.in_(team_ids),
                RelegationPlayoff.away_team_id.in_(team_ids),
                RelegationPlayoff.winner_team_id.in_(team_ids),
            )
        ).delete(synchronize_session=False)
        db.query(TeamSeasonHistory).filter(TeamSeasonHistory.team_id.in_(team_ids)).delete(synchronize_session=False)
        db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.team_id.in_(team_ids)).delete(synchronize_session=False)
        db.query(PlayerSeasonStats).filter(PlayerSeasonStats.team_id.in_(team_ids)).delete(synchronize_session=False)

        player_ids = set(db.scalars(select(Player.id).where(Player.team_id.in_(team_ids))).all())
        if player_ids:
            db.query(PlayerSkills).filter(PlayerSkills.player_id.in_(player_ids)).delete(synchronize_session=False)
            db.query(PlayerSeasonStats).filter(PlayerSeasonStats.player_id.in_(player_ids)).delete(
                synchronize_session=False
            )
            db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.player_id.in_(player_ids)).delete(
                synchronize_session=False
            )
            db.query(Player).filter(Player.id.in_(player_ids)).delete(synchronize_session=False)

        db.query(Team).filter(Team.id.in_(team_ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
