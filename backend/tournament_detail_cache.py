"""
FILE GUIDE — In-memory tournament detail payload cache
======================================================

Caches serialized GET /api/tournaments/{id} payloads (slim or full) for the
single-user sim process. Invalidate on sim/advance/mutation so scores stay fresh.

Who calls it:
  - routers/tournaments.py — read-through on detail GET; clear on writes
  - sim/commit.py — clear after any persisted simulation step
"""

from __future__ import annotations

import copy
import time
from threading import Lock

# Short TTL as a safety net; invalidate-on-write is the primary freshness path.
DEFAULT_TTL_SECONDS = 60.0

_lock = Lock()
# key: (tournament_id, include_games) -> (expires_at, payload)
_cache: dict[tuple[int, bool], tuple[float, dict]] = {}


def get_tournament_detail(tournament_id: int, *, include_games: bool) -> dict | None:
    """Return a deep copy of a cached detail payload, or None if missing/expired."""
    key = (int(tournament_id), bool(include_games))
    now = time.monotonic()
    with _lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if expires_at <= now:
            _cache.pop(key, None)
            return None
        return copy.deepcopy(payload)


def set_tournament_detail(
    tournament_id: int,
    *,
    include_games: bool,
    payload: dict,
    ttl_seconds: float = DEFAULT_TTL_SECONDS,
) -> None:
    """Store a deep copy of a detail payload."""
    key = (int(tournament_id), bool(include_games))
    expires_at = time.monotonic() + max(0.0, float(ttl_seconds))
    with _lock:
        _cache[key] = (expires_at, copy.deepcopy(payload))


def invalidate_tournament_detail(tournament_id: int | None = None) -> None:
    """Drop one tournament's cached payloads, or clear the whole cache."""
    with _lock:
        if tournament_id is None:
            _cache.clear()
            return
        tid = int(tournament_id)
        for key in list(_cache):
            if key[0] == tid:
                _cache.pop(key, None)


def clear_tournament_detail_cache() -> None:
    """Alias for full cache clear (sim commit / world load)."""
    invalidate_tournament_detail(None)
