"""
FILE GUIDE — club vs national team detection
============================================
What this file does:
    Tells the rest of the backend whether a Team row represents a club franchise
    (plays in a league) or a national team shell (country name, no league).

Who calls it:
    Serializers, roster logic, team records, ballpark/venue code, and nation
    ratings all use these checks to branch behavior.

Key concepts:
    - National team shell: league_id is empty, name equals country, no nickname.
    - Club team: belongs to a league and has a city/nickname identity.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement

from backend.models import Team


def is_national_team(team: Team) -> bool:
    """Return True when this team row is a national squad, not a club franchise."""
    # Plain: national shells use the country name and have no league or nickname
    return team.league_id is None and team.name == team.country and not team.nick_name


def is_club_team(team: Team) -> bool:
    """Return True when this team belongs to a professional league."""
    return team.league_id is not None


def club_team_clause() -> ColumnElement[bool]:
    """SQLAlchemy filter expression: only rows with a league_id (club teams)."""
    return Team.league_id.is_not(None)
