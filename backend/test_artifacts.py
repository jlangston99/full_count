"""
FILE GUIDE — test artifact detection
====================================
What this file does:
    Identifies tournaments (and leagues) created by automated tests or local
    debugging that should not appear in normal player-facing UI or API lists.

Who calls it:
    postseason_seed.repair_test_tournament_artifacts (delete on startup repair)
    routers.tournaments (filter list/detail responses)
    routers.logos (skip missing-logo checks for throwaway events)
"""

from __future__ import annotations

import re

from backend.models import League, Tournament

_TEST_TICKET_NAME = re.compile(r"^SIM-?\d+\b", re.IGNORECASE)

_TEST_TOURNAMENT_EXACT_NAMES = frozenset(
    {
        "t",
        "Delete Me",
    }
)

_TEST_TOURNAMENT_PREFIXES = (
    "Sort Test ",
    "Delete Bulk ",
    "Test ",
)

_TEST_TOURNAMENT_SUFFIXES = (
    " Test",
    " Debug",
)

_TEST_LEAGUE_PREFIXES = (
    "Sort Test ",
    "Test ",
)

_TEST_LEAGUE_SUFFIXES = (
    " Test",
    " Debug",
)


def is_test_tournament(tournament: Tournament) -> bool:
    """Return True when a tournament row is a dev/test artifact, not real content."""
    name = (tournament.name or "").strip()
    if not name:
        return False
    if tournament.season >= 2090:
        return True
    if _TEST_TICKET_NAME.match(name):
        return True
    if name in _TEST_TOURNAMENT_EXACT_NAMES:
        return True
    if name.startswith(_TEST_TOURNAMENT_PREFIXES):
        return True
    if name.endswith(_TEST_TOURNAMENT_SUFFIXES):
        return True
    return False


def is_test_league(league: League) -> bool:
    """Return True when a league row is a dev/test artifact, not real content."""
    name = (league.name or "").strip()
    if not name:
        return False
    if name.startswith(_TEST_LEAGUE_PREFIXES):
        return True
    if name.endswith(_TEST_LEAGUE_SUFFIXES):
        return True
    return False
