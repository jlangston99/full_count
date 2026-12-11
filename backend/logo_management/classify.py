"""
FILE GUIDE — logo_management/classify.py
========================================
Active / Historical / New status assignment (SIM-354 Phase 1).

Rules:
  - Active: file path matches a current entity logo assignment (or resolved variant).
  - Historical: in the game logo repository but not currently assigned — still protected.
  - New: under the new/unsorted library — never auto-promoted to Active.
  - Re-scan never demotes Active/Historical → New.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import SessionLocal
from backend.logo_management import config
from backend.logo_utils import resolve_logo_variants
from backend.models import Ballpark, League, Team, Tournament
from backend.team_scope import is_national_team


def _normalize_logo_ref(value: str | None, static_dir: Path) -> str | None:
    if not value:
        return None
    raw = value.strip().replace("\\", "/")
    if not raw:
        return None
    # Common stored forms: /static/logos/..., logos/..., static/logos/...
    for prefix in ("/static/", "static/"):
        if raw.startswith(prefix):
            rel = raw[len(prefix) :]
            return str((static_dir / rel).resolve())
    if raw.startswith("logos/"):
        return str((static_dir / raw).resolve())
    path = Path(raw)
    if path.is_absolute():
        return str(path.resolve())
    return str((static_dir / raw).resolve())


def _add_resolved_variants(active: set[str], static_dir: Path, folder: str, name: str, nick: str | None) -> None:
    try:
        variants = resolve_logo_variants(folder, name, nick) or {}
    except Exception:
        return
    for url in variants.values():
        normalized = _normalize_logo_ref(url, static_dir)
        if normalized:
            active.add(normalized)


def collect_active_logo_paths(session: Session | None = None) -> set[str]:
    """Absolute filesystem paths currently used by entities (stored + resolved variants)."""
    static_dir = get_settings().static_dir
    own_session = session is None
    db = session or SessionLocal()
    active: set[str] = set()
    try:
        for model in (Team, League, Tournament, Ballpark):
            for (logo_path,) in db.execute(select(model.logo_path)).all():
                normalized = _normalize_logo_ref(logo_path, static_dir)
                if normalized:
                    active.add(normalized)

        for team in db.scalars(select(Team)).all():
            if is_national_team(team):
                _add_resolved_variants(active, static_dir, "nations", team.name, team.abbreviation)
            else:
                _add_resolved_variants(active, static_dir, "teams", team.name, team.nick_name)

        for league in db.scalars(select(League)).all():
            _add_resolved_variants(active, static_dir, "leagues", league.name, league.abbreviation)

        for tournament in db.scalars(select(Tournament)).all():
            _add_resolved_variants(
                active, static_dir, "tournaments", tournament.name, tournament.abbreviation
            )
    finally:
        if own_session:
            db.close()
    return active


def classify_assets(conn: sqlite3.Connection, active_paths: set[str] | None = None) -> dict[str, int]:
    """
    Recompute statuses for inventory rows.

    Protected statuses are never demoted to New. Game-repo files become Active
    or Historical; new-library files stay New (unless already protected).
    """
    if active_paths is None:
        try:
            active_paths = collect_active_logo_paths()
        except Exception:
            # No world DB / empty save — treat none as active.
            active_paths = set()

    counts = {
        config.STATUS_ACTIVE: 0,
        config.STATUS_HISTORICAL: 0,
        config.STATUS_NEW: 0,
        config.STATUS_ERROR: 0,
        "unchanged_protected": 0,
    }

    rows = conn.execute(
        "SELECT asset_id, repository, current_path, status, error FROM assets"
    ).fetchall()

    for row in rows:
        asset_id = row["asset_id"]
        repository = row["repository"]
        path = row["current_path"]
        prior = row["status"]
        error = row["error"]

        if error and not Path(path).is_file():
            new_status = config.STATUS_ERROR
        elif repository == config.REPO_GAME:
            if path in active_paths:
                new_status = config.STATUS_ACTIVE
            else:
                # Never demote Active→something weaker except Active↔Historical by assignment.
                new_status = config.STATUS_HISTORICAL
        else:
            # New library — never auto-Active. Keep protected if somehow set.
            if prior in config.PROTECTED_STATUSES:
                new_status = prior
                counts["unchanged_protected"] += 1
            else:
                new_status = config.STATUS_NEW

        if new_status != prior:
            conn.execute(
                "UPDATE assets SET status = ?, updated_at = datetime('now') WHERE asset_id = ?",
                (new_status, asset_id),
            )
        counts[new_status] = counts.get(new_status, 0) + 1

    conn.commit()
    return counts
