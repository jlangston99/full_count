"""SIM-244: Team history dashboard — YBY almanac links, last title, relocation identity."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from datetime import date

from backend.club_power_ratings import historical_power_rank_extrema
from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.enums import SeasonAwardType
from backend.main import app
from backend.models import (
    Base,
    Game,
    HallOfFameInductee,
    Player,
    PlayerSeasonStats,
    SeasonAward,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentEntry,
    TournamentStage,
)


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


def _seed_club_with_history(*, seasons: int = 3) -> tuple[int, int]:
    """Create a two-team league and archive ``seasons`` history rows for team 0."""
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "History Dashboard League",
                "abbreviation": "HDL",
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
        teams = db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all()
        club = teams[0]
        for offset in range(seasons):
            year = 1998 + offset
            db.add(
                TeamSeasonHistory(
                    team_id=club.id,
                    season=year,
                    league_id=league.id,
                    division_id=club.division_id,
                    wins=90 - offset,
                    losses=72 + offset,
                    final_standing=1 if offset == seasons - 1 else 2 + offset,
                )
            )
        db.commit()
        return club.id, league.id
    finally:
        db.close()


def test_three_season_history_has_almanac_links() -> None:
    _wipe()
    team_id, league_id = _seed_club_with_history(seasons=3)

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()

    history = body["league_history"]
    assert len(history) == 3
    paths = [row["almanac_path"] for row in history]
    assert paths == [
        f"/almanac/league/{league_id}/2000",
        f"/almanac/league/{league_id}/1999",
        f"/almanac/league/{league_id}/1998",
    ]

    for row in history:
        assert row["league_id"] == league_id
        assert row["almanac_path"].endswith(f"/{row['season']}")

    boxes = body["stat_boxes"]
    assert boxes["career_record"]["wins"] >= 90 + 89 + 88
    assert boxes["last_championship"]["display"] != "—" or body.get("last_championship") is not None
    # Most recent table title is 2000 (final_standing == 1)
    assert body["last_championship"]["season"] == 2000

    assert "awards" in body
    assert "hall_of_fame" in body
    assert body["retired_numbers"]["status"] == "live"
    assert body["retired_numbers"]["items"] == []


def test_club_profile_new_record_scopes_and_badges() -> None:
    _wipe()
    team_id, _league_id = _seed_club_with_history(seasons=3)

    db = SessionLocal()
    try:
        team = db.get(Team, team_id)
        second = db.scalars(select(Team).where(Team.id != team_id).limit(1)).first()
        assert team is not None and second is not None
        db.add_all(
            [
                Game(
                    season=2000,
                    date=date(2000, 6, 1),
                    game_type="regular",
                    status="final",
                    league_id=team.league_id,
                    home_team_id=team.id,
                    away_team_id=second.id,
                    home_score=5,
                    away_score=3,
                ),
                Game(
                    season=2000,
                    date=date(2000, 6, 2),
                    game_type="tiebreaker",
                    status="final",
                    league_id=team.league_id,
                    home_team_id=second.id,
                    away_team_id=team.id,
                    home_score=2,
                    away_score=4,
                ),
                Game(
                    season=2000,
                    date=date(2000, 6, 3),
                    game_type="exhibition",
                    status="final",
                    league_id=team.league_id,
                    home_team_id=team.id,
                    away_team_id=second.id,
                    home_score=20,
                    away_score=0,
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    boxes = profile.json()["stat_boxes"]
    assert boxes["all_time_record"]["wins"] >= 2
    assert "current_event_record" in boxes
    assert "current_year_record" in boxes
    assert "nonleague_record" in boxes
    assert "cup_championships" in boxes
    assert "playoff_appearances" in boxes
    assert "division_titles" in boxes
    assert "gac_appearance" in boxes
    assert "power" in boxes
    assert "power_rank" in boxes
    assert "power_best_rank" in boxes
    assert "power_worst_rank" in boxes


def test_power_rank_badges_use_elo_extrema_at_each_rank() -> None:
    _wipe()
    team_id, _league_id = _seed_club_with_history(seasons=1)

    db = SessionLocal()
    try:
        team = db.get(Team, team_id)
        second = db.scalars(select(Team).where(Team.id != team_id).limit(1)).first()
        assert team is not None and second is not None
        third = Team(
            league_id=team.league_id,
            division_id=team.division_id,
            name="Gamma",
            nick_name="Rays",
            abbreviation="GAM",
            country="Germany",
            city="Hamburg",
        )
        db.add(third)
        db.flush()
        games = [
            # A reaches #1 at 1514 Elo, later falls to #3 at 1484.9, then
            # returns to #2. Current Elo must not be shown beside either rank.
            # Dates intentionally share a day to pin game-by-game snapshots.
            (date(2000, 6, 1), team.id, second.id, 5, 1),
            (date(2000, 6, 2), third.id, team.id, 5, 1),
            (date(2000, 6, 3), second.id, team.id, 5, 1),
            (date(2000, 6, 4), team.id, second.id, 5, 1),
        ]
        for game_date, home_id, away_id, home_score, away_score in games:
            db.add(
                Game(
                    season=2000,
                    date=game_date,
                    game_type="regular",
                    status="final",
                    league_id=team.league_id,
                    home_team_id=home_id,
                    away_team_id=away_id,
                    home_score=home_score,
                    away_score=away_score,
                )
            )
        db.commit()

        extrema = historical_power_rank_extrema(db, team_id)
        assert extrema["best"] == {"rank": 1, "rating": 1514.0}
        assert extrema["worst"] == {"rank": 3, "rating": 1484.9}
    finally:
        db.close()

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    boxes = profile.json()["stat_boxes"]
    assert boxes["power_best_rank"]["display"] == "#1 | 1514.0"
    assert boxes["power_worst_rank"]["display"] == "#3 | 1484.9"


def test_named_trophy_resolver_uses_event_files() -> None:
    from backend.team_profile import _trophy_image_path

    assert _trophy_image_path(
        category="world_cup",
        tournament_name="World Cup",
        abbreviation="WC",
    ).endswith("/world_cup.png")
    assert _trophy_image_path(
        category="gac",
        tournament_name="Global Assembly of Champions",
        abbreviation="GAC",
    ).endswith("/global_assembly_of_champions.png")
    assert _trophy_image_path(
        category="other",
        tournament_name="Copa América",
        abbreviation="COP",
    ).endswith("/copa_america.png")
    assert _trophy_image_path(
        category="table_champion",
    ).endswith("/league_table.png")


def test_euro_trophy_uses_trademark_file_for_name_variants() -> None:
    from backend.team_profile import _trophy_image_path, _trophy_image_slug

    for name in ("The Euro™", "The Euro", "the euro tm", "Euro", "EURO"):
        assert _trophy_image_slug(name) == "the_euro"
        assert _trophy_image_path(
            category="regional",
            tournament_name=name,
            abbreviation="EURO",
        ) == "/static/logos/trophies/the_euro™.png"


def test_euro_trophy_static_url_serves_trademark_file() -> None:
    for path in (
        "/static/logos/trophies/the_euro™.png",
        "/static/logos/trophies/the_euro%E2%84%A2.png",
    ):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")


def test_relocation_keeps_history_under_same_team_id() -> None:
    _wipe()
    team_id, league_id = _seed_club_with_history(seasons=3)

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
    assert relocated.json()["history_rows_preserved"] == 3

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200
    body = profile.json()
    assert body["team_id"] == team_id
    assert len(body["league_history"]) == 3
    assert all(row["almanac_path"] for row in body["league_history"])
    assert any(evt["event_type"] == "relocation" for evt in body["franchise_events"])
    assert body["header"]["city"] == "Hamburg"
    # Almanac paths still use archived league id (franchise identity unchanged).
    assert all(f"/almanac/league/{league_id}/" in row["almanac_path"] for row in body["league_history"])


def test_awards_and_hof_hooks_on_profile() -> None:
    _wipe()
    team_id, league_id = _seed_club_with_history(seasons=1)

    db = SessionLocal()
    try:
        player = Player(
            name="Club Legend",
            team_id=team_id,
            position="1B",
            age=40,
            debut_age=22,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=False,
            retired_season=2000,
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerSeasonStats(
                player_id=player.id,
                season=1998,
                team_id=team_id,
                games=140,
                pa=600,
                ab=540,
                hits=180,
                hr=40,
                rbi=120,
            )
        )
        db.add(
            SeasonAward(
                slot_key=f"league:{league_id}:1998:mvp:",
                league_id=league_id,
                season=1998,
                award_type=SeasonAwardType.MVP,
                position="",
                player_id=player.id,
                team_id=team_id,
                formula_snapshot={},
            )
        )
        db.add(
            HallOfFameInductee(
                player_id=player.id,
                class_season=2005,
                points=120.0,
                formula_snapshot={"career": {"hr": 40, "hits": 180}},
            )
        )
        db.commit()
    finally:
        db.close()

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200
    body = profile.json()
    assert len(body["awards"]) == 1
    assert body["awards"][0]["award_type"] == SeasonAwardType.MVP
    assert body["awards"][0]["player_name"] == "Club Legend"
    assert len(body["hall_of_fame"]) == 1
    assert body["hall_of_fame"][0]["player_name"] == "Club Legend"
    assert body["hall_of_fame"][0]["class_season"] == 2005


def test_total_trophies_counts_cup_and_playoff_titles_once() -> None:
    """SIM-482 UAT shape: Chicago Rush won American Cup 2003 + NAPLI Playoffs 2002.

    The American Cup is authored as type=league_cup (category ``other``), so
    summing only the league/preseason/playoff/GAC boxes undercounted the
    trophy case. Runner-up/eliminated entries are appearances, not trophies.
    """
    _wipe()
    team_id, league_id = _seed_club_with_history(seasons=1)

    db = SessionLocal()
    try:
        team = db.get(Team, team_id)
        assert team is not None
        team.name = "Chicago"
        team.nick_name = "Rush"
        team.abbreviation = "CHI"

        # Rush's actual save has four straight #2 table finishes — no table titles.
        for row in db.scalars(select(TeamSeasonHistory).where(TeamSeasonHistory.team_id == team_id)).all():
            row.final_standing = 2
        for season in (2001, 2002, 2003):
            db.add(
                TeamSeasonHistory(
                    team_id=team_id,
                    season=season,
                    league_id=league_id,
                    division_id=team.division_id,
                    wins=60 + season - 2000,
                    losses=40 - season + 2000,
                    final_standing=2,
                )
            )

        def _add_event(
            *,
            name: str,
            abbreviation: str,
            tournament_type: str,
            phase: str,
            season: int,
            stages: list[tuple[str, str]],
        ) -> None:
            tournament = Tournament(
                name=name,
                abbreviation=abbreviation,
                type=tournament_type,
                team_source="club",
                season=season,
                phase=phase,
                league_id=league_id if tournament_type == "postseason_i" else None,
                status="complete",
                is_recurring=True,
            )
            db.add(tournament)
            db.flush()
            for stage_number, (stage_name, entry_status) in enumerate(stages, start=1):
                stage = TournamentStage(
                    tournament_id=tournament.id,
                    stage_number=stage_number,
                    name=stage_name,
                    format="single_elim",
                    status="complete",
                    config={"team_count": 4},
                )
                db.add(stage)
                db.flush()
                db.add(
                    TournamentEntry(
                        tournament_id=tournament.id,
                        stage_id=stage.id,
                        team_id=team_id,
                        seed=1,
                        status=entry_status,
                    )
                )

        # Non-title appearances must not inflate the total.
        _add_event(
            name="NAPLI Playoffs",
            abbreviation="NAPLIP",
            tournament_type="postseason_i",
            phase="postseason_i",
            season=2001,
            stages=[("Playoffs", "eliminated")],
        )
        _add_event(
            name="NAPLI Playoffs",
            abbreviation="NAPLIP",
            tournament_type="postseason_i",
            phase="postseason_i",
            season=2002,
            stages=[("Playoffs", "champion")],
        )
        _add_event(
            name="American Cup",
            abbreviation="AMRC",
            tournament_type="league_cup",
            phase="",
            season=2002,
            stages=[("American Cup", "advanced"), ("Stage 2", "eliminated")],
        )
        _add_event(
            name="American Cup",
            abbreviation="AMRC",
            tournament_type="league_cup",
            phase="",
            season=2003,
            stages=[("American Cup", "advanced"), ("Stage 2", "champion")],
        )
        db.commit()
    finally:
        db.close()

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()
    boxes = body["stat_boxes"]

    assert [(row["season"], row["name"], row["category"]) for row in body["trophy_case"]] == [
        (2003, "American Cup", "other"),
        (2002, "NAPLI Playoffs", "league_playoffs"),
    ]
    assert boxes["total_trophies"] == {"count": 2, "display": "2"}
    assert boxes["total_trophies"]["count"] == len(body["trophy_case"])
    assert boxes["cup_championships"]["count"] == 1
    assert boxes["playoff_titles"]["count"] == 1
    assert boxes["league_titles"]["count"] == 0
    assert boxes["gac_titles"]["count"] == 0
    assert boxes["playoff_appearances"]["count"] == 2
    assert body["last_championship"]["name"] == "American Cup"
