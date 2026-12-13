"""SIM-553: Player List directory search, nations, All, and roster toggles."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import HallOfFameInductee, League, Nation, Player, PlayerSeasonStats, RetiredNumber, Team
from backend.player_directory import name_matches_query, split_player_name


client = TestClient(app)


def test_name_split_matches_first_last_and_full() -> None:
    assert split_player_name("Shohei Ohtani") == ("Shohei", "Ohtani")
    assert name_matches_query("Shohei Ohtani", "shohei")
    assert name_matches_query("Shohei Ohtani", "OHTANI")
    assert name_matches_query("Shohei Ohtani", "Shohei Ohtani")
    assert not name_matches_query("Shohei Ohtani", "Trout")


def _nation(db, name: str) -> Nation:
    nation = Nation(name=name, abbreviation=name[:3].upper(), baseball_quality=3)
    db.add(nation)
    db.flush()
    return nation


def _club(db, token: str, city: str) -> Team:
    league = League(
        name=f"Dir League {token}",
        abbreviation=f"D{token[:3]}".upper(),
        region="WORLD",
        type="Club",
        level="Pro",
    )
    db.add(league)
    db.flush()
    team = Team(
        name=f"{city} Club {token}",
        nick_name="Club",
        abbreviation=f"C{token[:2]}".upper(),
        league_id=league.id,
        country="Japan",
        city=city,
    )
    db.add(team)
    db.flush()
    return team


def _player(
    db,
    name: str,
    *,
    status: str,
    team_id: int | None,
    nation_id: int | None,
    secondary_nation_id: int | None = None,
    birth_city: str | None = None,
    birth_state: str | None = None,
    position: str = "SS",
    age: int = 28,
    active: bool = True,
    retired_season: int | None = None,
) -> Player:
    player = Player(
        name=name,
        team_id=team_id,
        nation_id=nation_id,
        secondary_nation_id=secondary_nation_id,
        birth_city=birth_city,
        birth_state=birth_state,
        position=position,
        age=age,
        debut_age=18,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=active,
        player_status=status,
        retired_season=retired_season,
    )
    db.add(player)
    db.flush()
    return player


def test_directory_search_nations_all_and_toggles() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        japan = _nation(db, f"Japan {token}")
        usa = _nation(db, f"USA {token}")
        team = _club(db, token, "Tokyo")
        rostered = _player(
            db,
            f"Shohei Ohtani {token}",
            status="pro",
            team_id=team.id,
            nation_id=japan.id,
            secondary_nation_id=usa.id,
            birth_city="Oshu",
            birth_state="Iwate",
            position="DH",
        )
        amateur = _player(
            db,
            f"Kid Amateur {token}",
            status="amateur",
            team_id=None,
            nation_id=japan.id,
            age=16,
        )
        free_agent = _player(
            db,
            f"Free Agent {token}",
            status="free_agent",
            team_id=None,
            nation_id=usa.id,
            position="SP",
        )
        retired = _player(
            db,
            f"Old Retired {token}",
            status="retired",
            team_id=None,
            nation_id=japan.id,
            position="1B",
            age=44,
            active=False,
            retired_season=2000,
        )
        rostered_retired = _player(
            db,
            f"Rostered Ghost {token}",
            status="retired",
            team_id=team.id,
            nation_id=usa.id,
            secondary_nation_id=japan.id,
            position="C",
            age=41,
            active=False,
            retired_season=2001,
        )
        db.add(
            PlayerSeasonStats(
                player_id=rostered.id,
                season=2000,
                team_id=team.id,
                games=10,
                pa=40,
                ops_plus=140,
            )
        )
        db.add(
            HallOfFameInductee(
                player_id=retired.id,
                class_season=2005,
                points=90.0,
            )
        )
        db.add(
            RetiredNumber(
                franchise_id=team.id,
                player_id=retired.id,
                number=17,
                season_retired=2001,
            )
        )
        db.commit()

        first = client.get("/api/players/directory", params={"q": "Shohei", "all": True, "limit": 50})
        assert first.status_code == 200, first.text
        first_ids = {row["id"] for row in first.json()["players"]}
        assert rostered.id in first_ids

        last = client.get("/api/players/directory", params={"q": "Ohtani", "all": True, "limit": 50})
        assert rostered.id in {row["id"] for row in last.json()["players"]}

        location = client.get(
            "/api/players/directory",
            params={"location": "Oshu", "all": True, "limit": 50},
        )
        assert rostered.id in {row["id"] for row in location.json()["players"]}

        club_city = client.get(
            "/api/players/directory",
            params={"location": "Tokyo", "q": token, "all": True, "limit": 50},
        )
        club_ids = {row["id"] for row in club_city.json()["players"]}
        assert rostered.id in club_ids

        one_nation = client.get(
            "/api/players/directory",
            params={"nation_id": usa.id, "q": token, "all": True, "limit": 50},
        )
        one_ids = {row["id"] for row in one_nation.json()["players"]}
        assert rostered.id in one_ids
        assert rostered_retired.id in one_ids
        assert amateur.id not in one_ids

        both = client.get(
            "/api/players/directory",
            params={"nation_id": japan.id, "nation_id_b": usa.id, "q": token, "all": True, "limit": 50},
        )
        both_ids = {row["id"] for row in both.json()["players"]}
        assert rostered.id in both_ids
        assert rostered_retired.id in both_ids
        assert free_agent.id not in both_ids

        default_pool = client.get("/api/players/directory", params={"q": token, "limit": 50})
        default_ids = {row["id"] for row in default_pool.json()["players"]}
        assert default_ids == {rostered.id}

        retired_pool = client.get(
            "/api/players/directory",
            params={"q": token, "on_roster": False, "retired": True, "limit": 50},
        )
        retired_rows = {row["id"]: row for row in retired_pool.json()["players"]}
        assert retired.id in retired_rows
        assert rostered_retired.id in retired_rows
        assert retired_rows[retired.id]["season_stats"] is None

        free_pool = client.get(
            "/api/players/directory",
            params={"q": token, "on_roster": False, "retired": False, "limit": 50},
        )
        assert {row["id"] for row in free_pool.json()["players"]} == {free_agent.id}

        union = client.get(
            "/api/players/directory",
            params={"q": token, "on_roster": True, "retired": True, "limit": 50},
        )
        union_ids = {row["id"] for row in union.json()["players"]}
        assert rostered.id in union_ids
        assert retired.id in union_ids
        assert rostered_retired.id in union_ids
        assert amateur.id not in union_ids
        assert free_agent.id not in union_ids

        everyone = client.get("/api/players/directory", params={"q": token, "all": True, "limit": 50})
        payload = everyone.json()
        everyone_ids = {row["id"] for row in payload["players"]}
        assert payload["total"] == 5
        assert everyone_ids == {rostered.id, amateur.id, free_agent.id, retired.id, rostered_retired.id}

        paged = client.get(
            "/api/players/directory",
            params={"q": token, "all": True, "limit": 2, "offset": 0},
        )
        assert paged.json()["total"] == 5
        assert len(paged.json()["players"]) == 2

        hof = client.get(
            "/api/players/directory",
            params={"q": token, "all": True, "hof": "yes", "limit": 50},
        )
        assert {row["id"] for row in hof.json()["players"]} == {retired.id}

        numbers = client.get(
            "/api/players/directory",
            params={"q": token, "all": True, "retired_number": "yes", "limit": 50},
        )
        assert {row["id"] for row in numbers.json()["players"]} == {retired.id}

        amateurs = client.get("/api/players/amateurs", params={"limit": 1})
        free_agents = client.get("/api/players/free-agents", params={"limit": 1})
        assert amateurs.status_code == 200
        assert free_agents.status_code == 200
    finally:
        db.close()
