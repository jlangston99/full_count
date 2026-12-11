"""
FILE GUIDE — latest completed simulation digest (SIM-508)
========================================================

Build a bounded, save-scoped digest of notable results from the newest
completed durable simulation job. The active save is its own SQLite file, so
querying the current engine already scopes to one save.

Who calls it:
    backend.routers.calendar.get_latest_results -> ``payload["digest"]``
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import SimulationJob, SimulationResult

MAX_DIGEST_ENTRIES = 8
MAX_DIGEST_GAMES = 5
COMPLETED_STATUS = "completed"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def latest_completed_job(db: Session) -> SimulationJob | None:
    """Newest durable job that actually finished (never queued/failed rows)."""
    return db.scalar(
        select(SimulationJob)
        .where(SimulationJob.status == COMPLETED_STATUS)
        .order_by(SimulationJob.finished_at.desc(), SimulationJob.id.desc())
    )


def _highlight_entries(payload: dict, *, season: int, limit: int) -> list[dict[str, Any]]:
    highlights = payload.get("highlights")
    if not isinstance(highlights, list):
        nested = payload.get("last_event")
        highlights = nested.get("highlights") if isinstance(nested, dict) else None
    if not isinstance(highlights, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in highlights:
        if not isinstance(item, dict):
            continue
        headline = str(item.get("headline") or "").strip()
        if not headline:
            continue
        tournament_id = item.get("tournament_id")
        game_id = item.get("game_id")
        league_id = item.get("league_id")
        if tournament_id is not None:
            href = f"/tournaments/{tournament_id}"
            kind = "tournament"
        elif game_id is not None:
            href = f"/games/{game_id}"
            kind = "game"
        elif league_id is not None:
            href = f"/leagues/{league_id}"
            kind = "league"
        else:
            href = None
            kind = "highlight"
        entries.append(
            {
                "headline": headline,
                "href": href,
                "kind": kind,
                "season": int(item.get("season") or season),
                "game_id": game_id,
                "tournament_id": tournament_id,
                "league_id": league_id,
            }
        )
        if len(entries) >= limit:
            break
    return entries


def _game_entries(payload: dict, *, season: int, limit: int) -> list[dict[str, Any]]:
    games = payload.get("games")
    if not isinstance(games, list) or not games:
        nested = payload.get("last_event")
        if isinstance(nested, dict) and isinstance(nested.get("games"), list):
            games = nested["games"]
        else:
            details = payload.get("details")
            games = details.get("games") if isinstance(details, dict) else None
    if not isinstance(games, list):
        return []
    entries: list[dict[str, Any]] = []
    for game in games:
        if not isinstance(game, dict):
            continue
        game_id = game.get("game_id") or game.get("id")
        headline = str(game.get("headline") or "").strip()
        if game_id is None and not headline:
            continue
        entries.append(
            {
                "headline": headline or f"Game {game_id}",
                "href": f"/games/{game_id}" if game_id is not None else None,
                "kind": "game",
                "season": int(game.get("season") or season),
                "game_id": game_id,
                "tournament_id": game.get("tournament_id"),
                "league_id": game.get("league_id"),
            }
        )
        if len(entries) >= limit:
            break
    return entries


def _dedupe(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for entry in entries:
        key = (str(entry.get("href") or ""), str(entry.get("headline") or ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
    return unique


def build_latest_digest(
    db: Session,
    *,
    season: int,
    result_payload: dict | None,
    result_created_at: datetime | None,
) -> dict[str, Any]:
    """Return digest metadata for one save's latest completed sim activity.

    The newest completed SimulationJob wins. If none exists, fall back to the
    standalone SimulationResult row so older saves still show a digest.
    """
    job = latest_completed_job(db)
    if job is not None:
        source_payload = job.result_payload if isinstance(job.result_payload, dict) else {}
        job_summary = {
            "id": job.id,
            "job_type": job.job_type,
            "status": job.status,
            "created_at": _iso(job.created_at),
            "finished_at": _iso(job.finished_at),
        }
    else:
        source_payload = result_payload if isinstance(result_payload, dict) else {}
        job_summary = None

    entries = _dedupe(
        _highlight_entries(
            source_payload,
            season=season,
            limit=MAX_DIGEST_ENTRIES,
        )
        + _game_entries(source_payload, season=season, limit=MAX_DIGEST_GAMES)
    )[:MAX_DIGEST_ENTRIES]

    return {
        "job": job_summary,
        "entries": entries,
        "save_id": active_save_id(),
        "generated_at": _iso(result_created_at),
        "max_entries": MAX_DIGEST_ENTRIES,
    }


def active_save_id() -> str:
    """Stable id for the current save (one SQLite file per world)."""
    try:
        from backend.database import get_active_db_path

        path = get_active_db_path()
        return str(path).replace("\\", "/").lower() if path is not None else "none"
    except Exception:
        return "none"