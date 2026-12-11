"""SIM-241: Expansion, relocation, realignment with FranchiseEvent audit log."""

from __future__ import annotations

import itertools

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Ballpark, CurrentSeasonState, FranchiseEvent, Player, Team, TeamSeasonHistory
from backend.seed import reset_database


client = TestClient(app)
_league_seq = itertools.count(1)


def _league_payload(name: str, abbreviation: str, teams: list[dict], **overrides):
    payload = {
        "name": name,
        "abbreviation": abbreviation,
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 20},
        "subleagues": [
            {
                "name": "Main",
                "divisions": [{"name": "East"}, {"name": "West"}],
            }
        ],
        "teams": teams,
    }
    payload.update(overrides)
    return payload


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def _create_league() -> tuple[int, dict[str, dict]]:
    n = next(_league_seq)
    created = client.post(
        "/api/leagues",
        json=_league_payload(
            f"Franchise Map League {n}",
            f"FM{n}",
            [
                {
                    "name": f"Lisbon{n}",
                    "nick_name": "Lions",
                    "abbreviation": f"L{n}",
                    "country": "Portugal",
                    "city": "Lisbon",
                    "subleague": "Main",
                    "division": "East",
                },
                {
                    "name": f"Porto{n}",
                    "nick_name": "Dragons",
                    "abbreviation": f"P{n}",
                    "country": "Portugal",
                    "city": "Porto",
                    "subleague": "Main",
                    "division": "West",
                },
            ],
        ),
    )
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    divisions = client.get(f"/api/leagues/{league_id}/divisions")
    assert divisions.status_code == 200
    divs = {d["name"]: d for d in divisions.json()["divisions"]}
    return league_id, divs


def setup_module() -> None:
    reset_database()


def test_expansion_adds_club_with_roster_and_event() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league()
    east = divs["East"]

    response = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": east["id"],
            "name": "Coimbra",
            "nick_name": "Scholars",
            "abbreviation": "COI",
            "country": "Portugal",
            "city": "Coimbra",
            "generate_roster": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    franchise_id = body["franchise_id"]
    assert body["team_id"] == franchise_id
    assert body["event"]["event_type"] == "expansion"
    assert body["event"]["event_type_label"] == "Expansion"
    assert body["event"]["team"]["id"] == franchise_id
    assert body["event"]["summary"]
    assert "Coimbra" in body["event"]["summary"]
    assert body["event"]["ballpark_name"]
    assert any("Coimbra" in line for line in body["event"]["detail_lines"])
    assert len(body["roster_added"]) >= 1

    db = SessionLocal()
    try:
        team = db.get(Team, franchise_id)
        assert team is not None
        assert team.league_id == league_id
        assert team.division_id == east["id"]
        assert team.city == "Coimbra"
        park = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
        assert park is not None
        assert park.city == "Coimbra"
        assert park.country == "Portugal"
        assert "Coimbra" in park.name
        players = db.scalars(select(Player).where(Player.team_id == franchise_id)).all()
        assert len(players) >= 9
        events = db.scalars(
            select(FranchiseEvent).where(
                FranchiseEvent.team_id == franchise_id,
                FranchiseEvent.event_type == "expansion",
            )
        ).all()
        assert len(events) == 1
    finally:
        db.close()


def test_relocation_preserves_franchise_id_and_season_history() -> None:
    _set_phase("offseason")
    league_id, _divs = _create_league()

    db = SessionLocal()
    try:
        team = db.scalar(
            select(Team).where(Team.league_id == league_id).order_by(Team.id).limit(1)
        )
        assert team is not None
        team_id = team.id
        old_city = team.city
        db.add(
            TeamSeasonHistory(
                team_id=team_id,
                season=2001,
                league_id=league_id,
                division_id=team.division_id,
                wins=88,
                losses=74,
                final_standing=2,
            )
        )
        db.add(
            TeamSeasonHistory(
                team_id=team_id,
                season=2000,
                league_id=league_id,
                division_id=team.division_id,
                wins=91,
                losses=71,
                final_standing=1,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": team_id,
            "name": "Faro",
            "nick_name": "Tides",
            "abbreviation": "FAR",
            "country": "Portugal",
            "city": "Faro",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["franchise_id"] == team_id
    assert body["history_rows_preserved"] == 2

    db = SessionLocal()
    try:
        team = db.get(Team, team_id)
        assert team is not None
        assert team.city == "Faro"
        assert team.name == "Faro"
        assert team.abbreviation == "FAR"
        assert team.city != old_city
        park = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
        assert park is not None
        assert park.city == "Faro"
        assert park.country == "Portugal"
        assert body["event"]["event_type_label"] == "Relocation"
        assert "Faro" in (body["event"]["summary"] or "")
        history = db.scalars(
            select(TeamSeasonHistory)
            .where(TeamSeasonHistory.team_id == team_id)
            .order_by(TeamSeasonHistory.season.desc())
        ).all()
        assert len(history) == 2
        assert history[0].season == 2001
        assert history[0].wins == 88
        assert history[1].final_standing == 1

        profile = client.get(f"/api/teams/{team_id}/profile")
        assert profile.status_code == 200
        profile_body = profile.json()
        assert any(row["season"] == 2001 for row in profile_body["league_history"])
        assert any(evt["event_type"] == "relocation" for evt in profile_body["franchise_events"])
    finally:
        db.close()


def test_realignment_does_not_orphan_past_standings() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league()
    east_id = divs["East"]["id"]
    west_id = divs["West"]["id"]

    db = SessionLocal()
    try:
        team = db.scalar(
            select(Team).where(Team.league_id == league_id, Team.division_id == east_id)
        )
        assert team is not None
        team_id = team.id
        archived_division = team.division_id
        db.add(
            TeamSeasonHistory(
                team_id=team_id,
                season=1997,
                league_id=league_id,
                division_id=archived_division,
                wins=80,
                losses=82,
                final_standing=3,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "realignment",
            "team_id": team_id,
            "division_id": west_id,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["moves"]) == 1
    assert body["moves"][0]["after"]["division_id"] == west_id

    db = SessionLocal()
    try:
        team = db.get(Team, team_id)
        assert team is not None
        assert team.division_id == west_id
        history = db.scalar(
            select(TeamSeasonHistory).where(
                TeamSeasonHistory.team_id == team_id,
                TeamSeasonHistory.season == 1997,
            )
        )
        assert history is not None
        assert history.division_id == archived_division
        assert history.division_id != west_id
    finally:
        db.close()


def test_mid_season_requires_acknowledge() -> None:
    _set_phase("league")
    league_id, divs = _create_league()

    blocked = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
            "name": "Braga",
            "nick_name": "Archers",
            "abbreviation": "BRA",
            "country": "Portugal",
            "city": "Braga",
        },
    )
    assert blocked.status_code == 400
    assert "acknowledge_mid_season" in blocked.json()["detail"]

    allowed = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
            "name": "Braga",
            "nick_name": "Archers",
            "abbreviation": "BRA",
            "country": "Portugal",
            "city": "Braga",
            "acknowledge_mid_season": True,
        },
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["warning"]


def test_list_franchise_events() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league()
    client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": divs["West"]["id"],
            "name": "Aveiro",
            "nick_name": "Lagoon",
            "abbreviation": "AVE",
            "country": "Portugal",
            "city": "Aveiro",
        },
    )
    listed = client.get("/api/commissioner/franchise-events?type=expansion&limit=20")
    assert listed.status_code == 200
    rows = listed.json()
    assert any(row["event_type"] == "expansion" for row in rows)
    aveiro = next(row for row in rows if row["payload"].get("abbreviation") == "AVE")
    assert aveiro["event_type_label"] == "Expansion"
    assert aveiro["team"]["abbreviation"] == "AVE"
    assert "Aveiro" in (aveiro["summary"] or "")
    assert aveiro["ballpark_name"]
    assert aveiro["division_name"]


def test_expansion_omitted_from_prior_season_standings() -> None:
    """Expansion clubs debut in the upcoming season, not last year's table at 0-0."""
    _set_phase("offseason")
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.season = 2010
        db.commit()

    league_id, divs = _create_league()
    created = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
            "name": "Evora",
            "nick_name": "Templars",
            "abbreviation": "EVO",
            "country": "Portugal",
            "city": "Evora",
        },
    )
    assert created.status_code == 200, created.text
    franchise_id = created.json()["franchise_id"]
    assert created.json()["event"]["effective_season"] == 2010

    prior = client.get(f"/api/standings?league={league_id}&season=2009")
    assert prior.status_code == 200
    assert all(row["id"] != franchise_id for row in prior.json())

    current = client.get(f"/api/standings?league={league_id}&season=2010")
    assert current.status_code == 200
    assert any(row["id"] == franchise_id for row in current.json())

    history = client.get(f"/api/history/standings/2009?league={league_id}")
    assert history.status_code == 200
    assert all(row["id"] != franchise_id for row in history.json())

    from backend.sim.relegation import process_season_end

    db = SessionLocal()
    try:
        team = db.get(Team, franchise_id)
        assert team is not None
        assert team.debut_season == 2010
        process_season_end(2009, db)
        db.commit()
        ghost = db.scalar(
            select(TeamSeasonHistory).where(
                TeamSeasonHistory.team_id == franchise_id,
                TeamSeasonHistory.season == 2009,
            )
        )
        assert ghost is None
    finally:
        db.close()


def test_relocation_multi_city_opponent_and_neutral() -> None:
    """Clubs can rotate home cities, or play at the opponent's park or a neutral site."""
    from datetime import date

    from backend.ballpark import resolve_game_park_factors
    from backend.game_venue import stamp_game_venue
    from backend.models import Ballpark, Game

    _set_phase("offseason")
    league_id, _divs = _create_league()

    db = SessionLocal()
    try:
        clubs = list(
            db.scalars(select(Team).where(Team.league_id == league_id).order_by(Team.id)).all()
        )
        assert len(clubs) >= 2
        home_id = clubs[0].id
        away_id = clubs[1].id
        park = db.scalars(select(Ballpark).limit(1)).first()
        assert park is not None
        original_hr = park.hr_factor
        park.hr_factor = 137
        away = db.get(Team, away_id)
        assert away is not None
        away.ballpark_id = park.id
        away.home_venue_policy = "own"
        db.commit()
        park_city = park.city
        park_id = park.id
    finally:
        db.close()

    multi = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": home_id,
            "home_venue_policy": "own",
            "cities": ["Lisbon", "Porto"],
        },
    )
    assert multi.status_code == 200, multi.text

    db = SessionLocal()
    try:
        home = db.get(Team, home_id)
        assert home is not None
        assert home.city == "Lisbon / Porto"
        assert home.home_venue_policy == "own"
    finally:
        db.close()

    opponent = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": home_id,
            "home_venue_policy": "opponent",
            "cities": [],
        },
    )
    assert opponent.status_code == 200, opponent.text

    db = SessionLocal()
    try:
        home = db.get(Team, home_id)
        away = db.get(Team, away_id)
        assert home is not None and away is not None
        assert home.city is None
        assert home.home_venue_policy == "opponent"
        assert away.ballpark_id == park_id
        home_game = Game(
            home_team_id=home_id,
            away_team_id=away_id,
            league_id=league_id,
            season=2010,
            date=date(2010, 5, 1),
            status="scheduled",
        )
        db.add(home_game)
        db.flush()
        stamp_game_venue(db, home_game, home_team=home)
        assert home_game.home_venue_city == park_city
        assert resolve_game_park_factors(db, home_game, home).hr == 137
        park = db.get(Ballpark, park_id)
        assert park is not None
        park.hr_factor = original_hr
        db.commit()
    finally:
        db.close()

    neutral = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": home_id,
            "home_venue_policy": "neutral",
            "cities": [],
        },
    )
    assert neutral.status_code == 200, neutral.text

    db = SessionLocal()
    try:
        home = db.get(Team, home_id)
        assert home is not None
        assert home.home_venue_policy == "neutral"
        assert home.city is None
        assert home.ballpark_id is None
        neutral_game = Game(
            home_team_id=home_id,
            away_team_id=away_id,
            league_id=league_id,
            season=2010,
            date=date(2010, 5, 2),
            status="scheduled",
        )
        db.add(neutral_game)
        db.flush()
        stamp_game_venue(db, neutral_game, home_team=home)
        assert neutral_game.home_venue_city == "Neutral site"
        assert resolve_game_park_factors(db, neutral_game, home).hr == 100
        db.commit()
    finally:
        db.close()


def test_expansion_reuses_existing_city_ballpark() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league()
    east = divs["East"]
    first = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": east["id"],
            "name": "Evora",
            "nick_name": "Walls",
            "abbreviation": "EVO",
            "country": "Portugal",
            "city": "Evora",
        },
    )
    assert first.status_code == 200, first.text
    park_id = first.json()["event"]["payload"]["ballpark_id"]
    assert park_id is not None

    second = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "expansion",
            "league_id": league_id,
            "division_id": east["id"],
            "name": "Evora B",
            "nick_name": "Aqueducts",
            "abbreviation": "EVB",
            "country": "Portugal",
            "city": "Evora",
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["event"]["payload"]["ballpark_id"] == park_id
