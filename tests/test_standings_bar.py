"""SIM-312: authored standings bar persists on clubs and national teams."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.database import SessionLocal
from backend.models import League, Team
from backend.routers.stats import get_standings
from backend.serializers import team_payload
from backend.standings_bar import normalize_standings_bar
from backend.updates import update_team_from_payload

BAR = {
    "bars": ["#ff00aa", "00ffaa"],
    "background": "#101010",
    "text": "#f5e642",
}


def _bar():
    return normalize_standings_bar(BAR)


def test_normalize_standings_bar_shape() -> None:
    assert _bar() == {
        "bars": ["#FF00AA", "#00FFAA"],
        "background": "#101010",
        "text": "#F5E642",
    }
    assert normalize_standings_bar(None) is None
    with pytest.raises(HTTPException):
        normalize_standings_bar({"bars": ["#FF00AA"] * 5, "background": "#000000", "text": "#FFFFFF"})
    with pytest.raises(HTTPException):
        normalize_standings_bar({"bars": ["red"], "background": "#000000", "text": "#FFFFFF"})


def test_club_and_national_team_bar_round_trip_in_standings() -> None:
    db = SessionLocal()
    league_id = None
    club_id = None
    nation_id = None
    try:
        league = League(
            name="SIM312 Bar League",
            abbreviation="S312",
            region="Test",
            type="pro",
        )
        db.add(league)
        db.flush()
        club = Team(
            name="Bar Club",
            nick_name="Stripes",
            abbreviation="BARC",
            country="Testland",
            league_id=league.id,
            logo_path="logos/teams/bar_club_stripes_112233_AABBCC.png",
            color_primary="#111111",
            color_secondary="#222222",
        )
        nation = Team(
            name="Testland",
            nick_name="",
            abbreviation="TST",
            country="Testland",
            league_id=None,
            color_primary="#333333",
            color_secondary="#444444",
        )
        db.add_all([club, nation])
        db.commit()
        league_id, club_id, nation_id = league.id, club.id, nation.id

        assert team_payload(club)["standings_bar"] is None
        assert team_payload(nation)["standings_bar"] is None

        update_team_from_payload(db, club.id, {"standings_bar": BAR})
        update_team_from_payload(db, nation.id, {"standings_bar": BAR})
        db.expire_all()
        club = db.get(Team, club_id)
        nation = db.get(Team, nation_id)
        assert team_payload(club)["standings_bar"] == _bar()
        assert team_payload(nation)["standings_bar"] == _bar()

        rows = get_standings(league=league_id, season=2000, db=db)
        match = [row for row in rows if row["id"] == club_id]
        assert len(match) == 1
        assert match[0]["standings_bar"] == _bar()

        update_team_from_payload(db, club.id, {"standings_bar": None})
        update_team_from_payload(db, nation.id, {"standings_bar": None})
        db.expire_all()
        assert team_payload(db.get(Team, club_id))["standings_bar"] is None
        assert team_payload(db.get(Team, nation_id))["standings_bar"] is None
    finally:
        if club_id is not None:
            club = db.get(Team, club_id)
            if club is not None:
                db.delete(club)
        if nation_id is not None:
            nation = db.get(Team, nation_id)
            if nation is not None:
                db.delete(nation)
        if league_id is not None:
            league = db.get(League, league_id)
            if league is not None:
                db.delete(league)
        db.commit()
        db.close()
