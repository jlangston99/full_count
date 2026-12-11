"""SIM-233: league-season and tournament almanac snapshots."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

pytestmark = pytest.mark.serial

from backend.almanac import (
    build_league_season_almanac_payload,
    build_tournament_almanac_payload,
    get_league_season_almanac,
    get_tournament_almanac,
    write_league_season_almanacs_for_season,
    write_tournament_almanac,
)
from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.models import (
    Base,
    LeagueSeasonAlmanac,
    Player,
    PlayerSeasonStats,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentEntry,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.sim.relegation import process_season_end
from fastapi.testclient import TestClient

from backend.main import app


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def test_league_almanac_written_at_season_end() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Almanac League",
                "abbreviation": "ALM",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 4},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Alpha", "nick_name": "A", "abbreviation": "ALA", "country": "Germany", "city": "Berlin"},
                    {"name": "Beta", "nick_name": "B", "abbreviation": "BET", "country": "Germany", "city": "Munich"},
                ],
            },
        )
        teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
        teams[0].wins, teams[0].losses = 3, 1
        teams[1].wins, teams[1].losses = 1, 3
        player = Player(
            name="Slugger One",
            team_id=teams[0].id,
            position="1B",
            age=26,
            debut_age=22,
            peak_age=28,
            bats="R",
            throws="R",
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerSeasonStats(
                player_id=player.id,
                season=2000,
                team_id=teams[0].id,
                games=4,
                pa=20,
                ab=18,
                hits=8,
                hr=2,
                bb=2,
                so=3,
                avg=0.444,
                obp=0.500,
                slg=0.722,
                ops=1.222,
                ops_plus=150,
            )
        )
        db.commit()

        process_season_end(2000, db)
        db.commit()

        rows = db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.league_id == league.id)).all()
        assert len(rows) == 1
        payload = rows[0].payload
        assert payload["kind"] == "league_season"
        assert payload["season"] == 2000
        assert payload["champion"]["abbreviation"] == "ALA"
        assert len(payload["standings"]) == 2
        assert payload["batting_leaders"]["ops_plus"][0]["player_name"] == "Slugger One"
    finally:
        db.close()


def test_league_almanac_api_endpoint() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "API League",
                "abbreviation": "API",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "One", "nick_name": "O", "abbreviation": "ONE", "country": "Germany", "city": "Berlin"},
                ],
            },
        )
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1999,
                league_id=league.id,
                division_id=team.division_id,
                wins=10,
                losses=5,
                final_standing=1,
                movement="stayed",
            )
        )
        write_league_season_almanacs_for_season(db, 1999)
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get(f"/api/almanac/league/{league.id}/season/1999")
    assert response.status_code == 200
    body = response.json()
    assert body["league_name"] == "API League"
    assert body["champion"]["wins"] == 10
    assert body["standings"][0]["final_standing"] == 1


def test_league_almanac_backfill_from_history() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Backfill League",
                "abbreviation": "BF",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Old", "nick_name": "O", "abbreviation": "OLD", "country": "Germany", "city": "Berlin"},
                ],
            },
        )
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1998,
                league_id=league.id,
                division_id=team.division_id,
                wins=8,
                losses=8,
                final_standing=1,
                movement="stayed",
            )
        )
        db.commit()
        payload = get_league_season_almanac(db, league_id=league.id, season=1998)
        assert payload is not None
        assert payload["season"] == 1998
        assert db.scalar(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.league_id == league.id))
    finally:
        db.close()


def test_tournament_almanac_payload_requires_complete_status() -> None:
    _wipe()
    db = SessionLocal()
    try:
        from backend.models import Tournament

        tournament = Tournament(
            name="Test Cup",
            season=2000,
            type="international",
            status="pending",
            phase="preseason",
        )
        db.add(tournament)
        db.commit()
        assert build_league_season_almanac_payload(db, league_id=999, season=2000) is None
        row = write_tournament_almanac(db, tournament.id)
        assert row is None
        tournament.status = "complete"
        db.commit()
        row = write_tournament_almanac(db, tournament.id)
        assert row is None  # no champion yet
        assert db.scalar(select(TournamentAlmanac).where(TournamentAlmanac.tournament_id == tournament.id)) is None
    finally:
        db.close()


def test_league_almanac_api_backfill_persists_row() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Persist League",
                "abbreviation": "PER",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Persist", "nick_name": "P", "abbreviation": "PER", "country": "Germany", "city": "Berlin"},
                ],
            },
        )
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1997,
                league_id=league.id,
                division_id=team.division_id,
                wins=12,
                losses=6,
                final_standing=1,
                movement="stayed",
            )
        )
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get(f"/api/almanac/league/{league.id}/season/1997")
    assert response.status_code == 200
    body = response.json()
    assert body["standings"][0]["wins"] == 12

    verify = SessionLocal()
    try:
        row = verify.scalar(
            select(LeagueSeasonAlmanac).where(
                LeagueSeasonAlmanac.league_id == league.id,
                LeagueSeasonAlmanac.season == 1997,
            )
        )
        assert row is not None
        assert row.payload["standings"][0]["final_standing"] == 1
    finally:
        verify.close()


def test_league_almanac_repairs_empty_snapshot() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Repair League",
                "abbreviation": "REP",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Repair", "nick_name": "R", "abbreviation": "REP", "country": "Germany", "city": "Berlin"},
                ],
            },
        )
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=1996,
                league_id=league.id,
                division_id=team.division_id,
                wins=9,
                losses=9,
                final_standing=1,
                movement="stayed",
            )
        )
        db.add(LeagueSeasonAlmanac(league_id=league.id, season=1996, payload={}))
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get(f"/api/almanac/league/{league.id}/season/1996")
    assert response.status_code == 200
    body = response.json()
    assert body["standings"][0]["wins"] == 9
    assert body["kind"] == "league_season"


def test_history_standings_use_archived_league_id() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league_a = create_league_from_payload(
            db,
            {
                "name": "League A",
                "abbreviation": "LGA",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Moved", "nick_name": "M", "abbreviation": "MOV", "country": "Germany", "city": "Berlin"},
                ],
            },
        )
        league_b = create_league_from_payload(
            db,
            {
                "name": "League B",
                "abbreviation": "LGB",
                "region": "Europe",
                "type": "Club",
                "level": "2",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Other", "nick_name": "O", "abbreviation": "OTH", "country": "Germany", "city": "Munich"},
                ],
            },
        )
        team = db.scalar(select(Team).where(Team.league_id == league_a.id))
        assert team is not None
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=2005,
                league_id=league_a.id,
                division_id=team.division_id,
                wins=10,
                losses=10,
                final_standing=1,
                movement="relegated",
            )
        )
        team.league_id = league_b.id
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/history/standings/2005")
    assert response.status_code == 200
    row = next(item for item in response.json() if item["abbreviation"] == "MOV")
    assert row["league_id"] == league_a.id


def test_tournament_almanac_includes_stage_standings() -> None:
    """SIM-341: edition almanac freezes pool group tables and bracket stages."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(6)).all())
        assert len(teams) == 6
        group_a_teams = teams[:3]
        group_b_teams = teams[3:]

        tournament = Tournament(
            name="Stage Archive Cup",
            abbreviation="SAC",
            type="international",
            team_source="club",
            season=2000,
            phase="intl_phase_i",
            status="complete",
        )
        db.add(tournament)
        db.flush()

        pool = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Group Stage",
            format="pool_play",
            status="complete",
            config={"games_per_pair": 1, "groups": [{"name": "Group A"}, {"name": "Group B"}]},
        )
        bracket = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name="Wildcard Bracket",
            format="single_elim",
            status="complete",
            config={"team_count": 4},
        )
        db.add(pool)
        db.add(bracket)
        db.flush()

        group_a = TournamentGroup(stage_id=pool.id, name="Group A")
        group_b = TournamentGroup(stage_id=pool.id, name="Group B")
        db.add(group_a)
        db.add(group_b)
        db.flush()

        for seed, team in enumerate(group_a_teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=pool.id,
                    group_id=group_a.id,
                    team_id=team.id,
                    seed=seed,
                    status="advanced" if seed <= 2 else "eliminated",
                )
            )
        for seed, team in enumerate(group_b_teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=pool.id,
                    group_id=group_b.id,
                    team_id=team.id,
                    seed=seed,
                    status="advanced" if seed <= 2 else "eliminated",
                )
            )

        finalists = [group_a_teams[0], group_a_teams[1], group_b_teams[0], group_b_teams[1]]
        champion = finalists[0]
        for seed, team in enumerate(finalists, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=bracket.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == champion.id else "eliminated",
                )
            )
        db.commit()

        payload = build_tournament_almanac_payload(db, tournament.id)
        assert payload is not None
        assert payload["team_source"] == "club"
        assert len(payload["stages"]) == 2

        pool_stage = payload["stages"][0]
        assert pool_stage["name"] == "Group Stage"
        assert pool_stage["format"] == "pool_play"
        assert pool_stage["games_included"] is False
        group_names = {group["name"] for group in pool_stage["groups"]}
        assert group_names == {"Group A", "Group B"}
        for group in pool_stage["groups"]:
            assert len(group["standings"]) == 3
            assert "games" not in group

        bracket_stage = payload["stages"][1]
        assert bracket_stage["name"] == "Wildcard Bracket"
        assert bracket_stage["format"] == "single_elim"
        assert len(bracket_stage["entries"]) == 4

        row = write_tournament_almanac(db, tournament.id)
        assert row is not None
        assert "stages" in row.payload
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get(f"/api/almanac/tournament/{tournament.id}")
    assert response.status_code == 200
    body = response.json()
    assert len(body["stages"]) == 2
    assert body["stages"][0]["groups"][0]["name"] in {"Group A", "Group B"}


def test_tournament_almanac_backfills_missing_stages() -> None:
    """Older snapshots without stages get stage archives patched on read."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        assert len(teams) == 2
        champion, runner_up = teams

        tournament = Tournament(
            name="Legacy Almanac Cup",
            abbreviation="LAC",
            type="gac",
            team_source="national",
            season=2001,
            phase="intl_phase_iii",
            status="complete",
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
            config={"team_count": 2},
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate((champion, runner_up), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == champion.id else "eliminated",
                )
            )
        # Pre-SIM-341 snapshot: usable but no stages key.
        legacy = {
            "kind": "tournament",
            "tournament_id": tournament.id,
            "season": 2001,
            "name": tournament.name,
            "type": "gac",
            "status": "complete",
            "champion": {"id": champion.id, "abbreviation": champion.abbreviation},
            "top_four": [{"id": champion.id, "place": 1, "tied": False}],
            "batting_leaders": {},
            "pitching_leaders": {},
            "awards": [],
        }
        db.add(TournamentAlmanac(tournament_id=tournament.id, payload=legacy))
        db.commit()

        payload = get_tournament_almanac(db, tournament.id)
        assert payload is not None
        assert "stages" in payload
        assert len(payload["stages"]) == 1
        assert payload["stages"][0]["name"] == "Final"
        assert payload["team_source"] == "national"

        stored = db.scalar(select(TournamentAlmanac).where(TournamentAlmanac.tournament_id == tournament.id))
        assert stored is not None
        assert "stages" in stored.payload
    finally:
        db.close()
