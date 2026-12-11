"""SIM-308: Franchise retired numbers — five-year rule, most-worn number, HoF hook."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.hall_of_fame import HOF_CONFIG, run_hall_of_fame_induction
from backend.main import app
from backend.models import Base, Player, PlayerSeasonStats, RetiredNumber, Team
from backend.retired_numbers import stable_uniform_number
from backend.team_scope import is_national_team


client = TestClient(app)


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _seed_club() -> int:
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Retired Numbers League",
                "abbreviation": "RNL",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 4},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {
                        "name": "Alpha",
                        "nick_name": "Aces",
                        "abbreviation": "ALA",
                        "country": "Germany",
                        "city": "Berlin",
                    },
                    {
                        "name": "Beta",
                        "nick_name": "Bats",
                        "abbreviation": "BET",
                        "country": "Germany",
                        "city": "Munich",
                    },
                ],
            },
        )
        club = db.scalar(select(Team).where(Team.league_id == league.id).order_by(Team.id))
        assert club is not None
        db.commit()
        return club.id
    finally:
        db.close()


def _add_player(
    db,
    *,
    team_id: int,
    name: str,
    seasons: list[int],
    numbers: list[int] | None = None,
    retired_season: int | None = None,
) -> Player:
    player = Player(
        name=name,
        team_id=team_id,
        position="1B",
        age=40,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
        is_active=retired_season is None,
        retired_season=retired_season,
    )
    db.add(player)
    db.flush()
    for index, season in enumerate(seasons):
        db.add(
            PlayerSeasonStats(
                player_id=player.id,
                season=season,
                team_id=team_id,
                uniform_number=None if numbers is None else numbers[index],
                games=140,
                pa=600,
                ab=520,
                hits=180,
                hr=35,
                rbi=110,
                ops_plus=150,
            )
        )
    db.flush()
    return player


def test_commissioner_retires_most_worn_number_and_pages_show_it() -> None:
    _wipe()
    team_id = _seed_club()
    db = SessionLocal()
    try:
        legend = _add_player(
            db,
            team_id=team_id,
            name="Number Legend",
            seasons=[1996, 1997, 1998, 1999, 2000, 2001],
            numbers=[12, 12, 12, 12, 44, 44],
        )
        brief = _add_player(
            db,
            team_id=team_id,
            name="Cup of Coffee",
            seasons=[1998, 1999, 2000, 2001],
            numbers=[8, 8, 8, 8],
        )
        db.commit()
        legend_id = legend.id
        brief_id = brief.id
    finally:
        db.close()

    refused = client.post(
        f"/api/teams/{team_id}/retired-numbers",
        json={"player_id": brief_id, "number": 99},
    )
    assert refused.status_code == 400, refused.text
    assert "5 or more" in refused.json()["detail"]

    # The body cannot pick a different number. 44 was worn twice; 12 was worn four times.
    honored = client.post(
        f"/api/teams/{team_id}/retired-numbers",
        json={"player_id": legend_id, "number": 99, "season_retired": 2002},
    )
    assert honored.status_code == 200, honored.text
    body = honored.json()
    assert body["number"] == 12
    assert body["player_id"] == legend_id
    assert body["franchise_id"] == team_id
    assert body["season_retired"] == 2002
    assert body["already_retired"] is False

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    retired = profile.json()["retired_numbers"]
    assert retired["status"] == "live"
    assert retired["message"] is None
    assert [row["number"] for row in retired["items"]] == [12]
    assert retired["items"][0]["player_name"] == "Number Legend"
    assert retired["items"][0]["season"] == 2002

    player = client.get(f"/api/players/{legend_id}")
    assert player.status_code == 200, player.text
    notes = player.json()["retired_numbers"]
    assert len(notes) == 1
    assert notes[0]["number"] == 12
    assert notes[0]["franchise_id"] == team_id
    assert notes[0]["team_name"] == "Alpha Aces"

    again = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": legend_id})
    assert again.status_code == 200, again.text
    assert again.json()["already_retired"] is True
    assert again.json()["number"] == 12


def test_two_players_cannot_share_a_retired_number() -> None:
    _wipe()
    team_id = _seed_club()
    db = SessionLocal()
    try:
        first = _add_player(
            db,
            team_id=team_id,
            name="First Forty-Two",
            seasons=[1990, 1991, 1992, 1993, 1994],
            numbers=[42, 42, 42, 42, 42],
        )
        second = _add_player(
            db,
            team_id=team_id,
            name="Second Forty-Two",
            seasons=[1995, 1996, 1997, 1998, 1999],
            numbers=[42, 42, 42, 7, 7],
        )
        db.commit()
        first_id = first.id
        second_id = second.id
    finally:
        db.close()

    ok = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": first_id})
    assert ok.status_code == 200, ok.text
    assert ok.json()["number"] == 42

    conflict = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": second_id})
    assert conflict.status_code == 409, conflict.text
    assert "42" in conflict.json()["detail"]

    db = SessionLocal()
    try:
        rows = list(db.scalars(select(RetiredNumber).where(RetiredNumber.franchise_id == team_id)).all())
        assert len(rows) == 1
        assert rows[0].player_id == first_id
        assert second_id != rows[0].player_id
    finally:
        db.close()


def test_tie_uses_the_latest_season_and_blank_history_uses_a_stable_number() -> None:
    _wipe()
    team_id = _seed_club()
    db = SessionLocal()
    try:
        tied = _add_player(
            db,
            team_id=team_id,
            name="Tie Breaker",
            seasons=[1990, 1991, 1992, 1993, 1994, 1995],
            numbers=[7, 7, 7, 9, 9, 9],
        )
        blank = _add_player(
            db,
            team_id=team_id,
            name="Unnumbered",
            seasons=[1990, 1991, 1992, 1993, 1994],
            numbers=None,
        )
        db.commit()
        tied_id = tied.id
        blank_id = blank.id
        expected_blank = stable_uniform_number(blank_id, team_id)
    finally:
        db.close()

    tied_honor = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": tied_id})
    assert tied_honor.status_code == 200, tied_honor.text
    assert tied_honor.json()["number"] == 9

    blank_honor = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": blank_id})
    assert blank_honor.status_code == 200, blank_honor.text
    assert blank_honor.json()["number"] == expected_blank

    player = client.get(f"/api/players/{blank_id}")
    worn = [row["uniform_number"] for row in player.json()["career_stats"]]
    assert worn
    assert set(worn) == {expected_blank}


def test_national_teams_skip_and_relocation_keeps_the_franchise() -> None:
    _wipe()
    team_id = _seed_club()
    db = SessionLocal()
    try:
        nation = Team(
            name="Japan",
            nick_name="",
            abbreviation="JPN",
            country="Japan",
            league_id=None,
        )
        db.add(nation)
        db.flush()
        assert is_national_team(nation)
        national_player = _add_player(
            db,
            team_id=nation.id,
            name="National Star",
            seasons=[1990, 1991, 1992, 1993, 1994, 1995],
            numbers=[3, 3, 3, 3, 3, 3],
        )
        legend = _add_player(
            db,
            team_id=team_id,
            name="Berlin Ace",
            seasons=[1990, 1991, 1992, 1993, 1994],
            numbers=[21, 21, 21, 21, 21],
        )
        db.commit()
        nation_id = nation.id
        national_player_id = national_player.id
        legend_id = legend.id
    finally:
        db.close()

    skipped = client.post(
        f"/api/teams/{nation_id}/retired-numbers",
        json={"player_id": national_player_id},
    )
    assert skipped.status_code == 400, skipped.text
    assert "National" in skipped.json()["detail"]

    honored = client.post(f"/api/teams/{team_id}/retired-numbers", json={"player_id": legend_id})
    assert honored.status_code == 200, honored.text
    assert honored.json()["number"] == 21

    relocated = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": team_id,
            "name": "Hamburg",
            "nick_name": "Harbor",
            "abbreviation": "HAM",
            "country": "Germany",
            "city": "Hamburg",
            "acknowledge_mid_season": True,
        },
    )
    assert relocated.status_code == 200, relocated.text
    assert relocated.json()["franchise_id"] == team_id

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert body["header"]["city"] == "Hamburg"
    assert body["retired_numbers"]["status"] == "live"
    assert len(body["retired_numbers"]["items"]) == 1
    assert body["retired_numbers"]["items"][0]["number"] == 21
    assert body["retired_numbers"]["items"][0]["franchise_id"] == team_id
    assert body["retired_numbers"]["items"][0]["player_id"] == legend_id

    national_profile = client.get(f"/api/teams/{nation_id}/profile")
    assert national_profile.status_code == 200, national_profile.text
    assert national_profile.json()["retired_numbers"]["status"] == "n/a"
    assert national_profile.json()["retired_numbers"]["items"] == []

    db = SessionLocal()
    try:
        assert db.scalar(select(RetiredNumber).where(RetiredNumber.franchise_id == nation_id)) is None
    finally:
        db.close()


def test_hall_of_fame_uses_the_same_retirement_rules() -> None:
    _wipe()
    wait = int(HOF_CONFIG["wait_years"])
    class_season = 2000 + wait
    db = SessionLocal()
    try:
        club = Team(
            name="Cooperstown",
            nick_name="Legends",
            abbreviation="COP",
            city="Cooperstown",
            country="USA",
        )
        nation = Team(
            name="Japan",
            nick_name="",
            abbreviation="JPN",
            country="Japan",
            league_id=None,
        )
        db.add_all([club, nation])
        db.flush()
        long_player = _add_player(
            db,
            team_id=club.id,
            name="Six Year Slugger",
            seasons=[1994, 1995, 1996, 1997, 1998, 1999],
            numbers=[12, 12, 12, 12, 44, 44],
            retired_season=2000,
        )
        short_player = _add_player(
            db,
            team_id=club.id,
            name="Four Year Flash",
            seasons=[1996, 1997, 1998, 1999],
            numbers=[8, 8, 8, 8],
            retired_season=2000,
        )
        national_player = _add_player(
            db,
            team_id=nation.id,
            name="National Immortal",
            seasons=[1994, 1995, 1996, 1997, 1998, 1999],
            numbers=[1, 1, 1, 1, 1, 1],
            retired_season=2000,
        )
        db.commit()
        club_id = club.id
        nation_id = nation.id
        long_id = long_player.id
        short_id = short_player.id
        national_id = national_player.id

        result = run_hall_of_fame_induction(db, class_season=class_season, announce=False)
        db.commit()
    finally:
        db.close()

    inducted_ids = {row["player_id"] for row in result["inducted"]}
    assert long_id in inducted_ids
    assert short_id in inducted_ids
    assert national_id in inducted_ids

    by_player = {row["player_id"]: row for row in result["retired_numbers"]}
    assert [item["number"] for item in by_player[long_id]["retired"]] == [12]
    assert by_player[long_id]["retired"][0]["franchise_id"] == club_id
    assert by_player[long_id]["retired"][0]["season_retired"] == class_season
    assert by_player[short_id]["retired"] == []
    assert any(item["reason"] == "under_5_years" for item in by_player[short_id]["refused"])
    assert by_player[national_id]["retired"] == []
    assert any(item["reason"] == "national_team" for item in by_player[national_id]["skipped"])

    db = SessionLocal()
    try:
        stored = list(db.scalars(select(RetiredNumber)).all())
        assert len(stored) == 1
        assert stored[0].player_id == long_id
        assert stored[0].franchise_id == club_id
        assert stored[0].number == 12
        assert db.scalar(select(RetiredNumber).where(RetiredNumber.player_id == short_id)) is None
        assert db.scalar(select(RetiredNumber).where(RetiredNumber.franchise_id == nation_id)) is None
    finally:
        db.close()
