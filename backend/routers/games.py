"""
FILE GUIDE — Individual game box scores & play-by-play
======================================================

API area: One finished (or scheduled) league/tournament game and its detail.

Example URLs:
  GET /api/games/{game_id}       — score, teams, date, full box score
  GET /api/games/{game_id}/log   — inning-by-inning play-by-play lines

Who calls it:
  - GameDetail.jsx — game summary at top, batting/pitching lines, event log.
  - League/team schedule links that route to `/games/:id`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import BoxScoreLinePlayer, Game, GameLog, GamePlayArchive
from backend.serializers import box_score_payload, game_log_payload, game_payload


router = APIRouter(prefix="/api/games", tags=["games"])


# =============================================================================
# Game summary + box score
# =============================================================================


@router.get("/{game_id}")
def get_game(game_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one game with merged box score statistics.

    The user sees the final (or scheduled) matchup: home/away names, runs,
    hits, errors, and per-player batting/pitching lines in standard box-score
    layout on the Game Detail page.
    """
    game = db.get(Game, game_id)
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found.")
    lines = db.scalars(select(BoxScoreLinePlayer).where(BoxScoreLinePlayer.game_id == game_id)).all()
    # Plain: core game fields plus nested box_score grouped by team/side.
    return {
        **game_payload(db, game),
        "box_score": box_score_payload(lines, db),
    }


# =============================================================================
# Play-by-play log
# =============================================================================


@router.get("/{game_id}/log")
def get_game_log(game_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return ordered play-by-play events for the game.

    On Game Detail the user scrolls an inning-by-inning log: pitches, outs,
    runs scored, substitutions, etc., in chronological order within each inning.
    """
    game = db.get(Game, game_id)
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found.")
    logs = db.scalars(select(GameLog).where(GameLog.game_id == game_id).order_by(GameLog.inning, GameLog.id)).all()
    # Full rows (interactive or verbose PBP) open immediately.
    if logs:
        return game_log_payload(logs, db)
    # SIM-298: compact blob. Current/last year is JSON; older seasons may be gzip.
    archive = db.get(GamePlayArchive, game_id)
    if archive is None:
        return []
    from backend.sim.play_archive import expand_play_archive

    return expand_play_archive(db, archive)
