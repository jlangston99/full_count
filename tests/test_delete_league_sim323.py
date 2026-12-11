"""SIM-323: offseason league delete keeps franchises by default, dissolve is optional."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import func, or_, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import (
    BerthRecipe,
    BoxScoreLinePlayer,
    CurrentSeasonState,
    Game,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSeasonAlmanac,
    LeagueSubLeague,
    Player,
    PlayerMilestone,
    PlayerSeasonStats,
    QualifierSpot,
    RecordBookEntry,
    RecordBreakEvent,
    RelegationRule,
    SeasonAward,
    Team,
    TeamSeasonHistory,
    Tournament,
)
from backend.seed import reset_database


client = TestClient(app)


def _base_league_payload(**overrides):
    payload = {
        "name": "Disposable Fold League",
        "abbreviation": "DFL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 20},
        "playoff": {"enabled": True, "mode": "top_n", "top_n": 4, "series_length": 7},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def _create_league(**overrides) -> dict:
    created = client.post("/api/leagues", json=_base_league_payload(**overrides))
    assert created.status_code == 200, created.text
    return created.json()


def _plant_competition(league_id: int) -> dict:
    """Games, promo/rel, playoff-adjacent rows, and one player career on the new league."""
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        season = int(state.season)
        teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
        assert len(teams) >= 2
        other_league_id = db.scalar(select(League.id).where(League.id != league_id))
        assert other_league_id is not None
        host = Tournament(
            name=f"Berth host {league_id}",
            type="international",
            season=season,
            team_source="club",
            status="upcoming",
        )
        db.add(host)
        db.flush()
        player = Player(
            name=f"Fold Batter {league_id}",
            team_id=teams[0].id,
            position="CF",
            age=28,
            debut_age=22,
            peak_age=29,
            bats="R",
            throws="R",
            is_active=True,
            player_status="pro",
        )
        db.add(player)
        db.flush()
        stats = PlayerSeasonStats(player_id=player.id, season=season, team_id=teams[0].id, hr=7, pa=100)
        db.add(stats)
        game = Game(
            league_id=league_id,
            home_team_id=teams[0].id,
            away_team_id=teams[1].id,
            date=date(season, 6, 1),
            season=season,
            status="final",
            home_score=4,
            away_score=2,
            game_type="regular",
        )
        db.add(game)
        db.flush()
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=teams[0].id,
                player_id=player.id,
                hr=1,
                ab=4,
            )
        )
        rule = RelegationRule(
            from_league_id=league_id,
            to_league_id=other_league_id,
            spots=1,
            rule_type="relegation",
        )
        db.add(rule)
        recipe = BerthRecipe(
            source_tournament_id=host.id,
            kind="league_table",
            source_league_id=league_id,
            spots=1,
        )
        db.add(recipe)
        db.flush()
        spot = QualifierSpot(
            target_season=season,
            source_league_id=league_id,
            source_tournament_id=host.id,
            qualifier_type="league_table",
            spots=1,
            recipe_id=recipe.id,
            status="pending",
        )
        db.add(spot)
        db.add(LeagueSeasonAlmanac(league_id=league_id, season=season, payload={"champion": "Lights"}))
        db.add(
            SeasonAward(
                slot_key=f"league:{league_id}:{season}:mvp:",
                league_id=league_id,
                season=season,
                award_type="mvp",
                player_id=player.id,
                team_id=teams[0].id,
                formula_snapshot={},
            )
        )
        db.add(
            RecordBookEntry(
                book_key=f"league:{league_id}",
                league_id=league_id,
                tournament_class="",
                record_key="hr",
                scope="season",
                holder_player_id=player.id,
                team_id=teams[0].id,
                value=7,
                season_set=season,
            )
        )
        db.add(
            RecordBreakEvent(
                book_key=f"league:{league_id}",
                league_id=league_id,
                tournament_class="",
                record_key="hr",
                scope="season",
                season=season,
                player_id=player.id,
                team_id=teams[0].id,
                new_value=7,
                headline="Fold record",
            )
        )
        milestone = PlayerMilestone(
            dedupe_key=f"league-delete:{league_id}:{player.id}",
            player_id=player.id,
            milestone_type="cycle",
            season=season,
            league_id=league_id,
            team_id=teams[0].id,
            game_id=game.id,
            payload={},
        )
        db.add(milestone)
        history = TeamSeasonHistory(
            team_id=teams[0].id,
            season=season,
            league_id=league_id,
            wins=10,
            losses=5,
        )
        db.add(history)
        playoff_id = db.scalar(
            select(Tournament.id).where(Tournament.league_id == league_id, Tournament.type == "postseason_i")
        )
        assert playoff_id is not None
        db.commit()
        return {
            "team_ids": [team.id for team in teams],
            "player_id": player.id,
            "stats_id": stats.id,
            "game_id": game.id,
            "rule_id": rule.id,
            "recipe_id": recipe.id,
            "spot_id": spot.id,
            "milestone_id": milestone.id,
            "history_id": history.id,
            "playoff_id": playoff_id,
            "host_id": host.id,
            "other_league_id": other_league_id,
        }
    finally:
        db.close()


def test_offseason_delete_keeps_teams_and_players_and_clears_competition() -> None:
    reset_database()
    _set_phase("offseason")
    league = _create_league()
    league_id = league["id"]
    planted = _plant_competition(league_id)

    preview = client.get(f"/api/leagues/{league_id}/delete-preview")
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["name"] == "Disposable Fold League"
    assert preview_body["team_count"] == 4
    assert preview_body["game_count"] >= 1
    assert preview_body["playoff_count"] >= 1
    assert preview_body["can_delete"] is True
    assert preview_body["default_mode"] == "keep_franchises"

    response = client.delete(f"/api/leagues/{league_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dissolve_clubs"] is False
    assert body["deleted_id"] == league_id

    listed = client.get("/api/leagues")
    assert listed.status_code == 200
    assert league_id not in {row["id"] for row in listed.json()}
    assert planted["other_league_id"] in {row["id"] for row in listed.json()}

    db = SessionLocal()
    try:
        assert db.get(League, league_id) is None
        assert db.scalar(select(func.count()).select_from(LeagueSubLeague).where(LeagueSubLeague.league_id == league_id)) == 0
        assert db.scalar(select(func.count()).select_from(LeagueDivision).where(LeagueDivision.league_id == league_id)) == 0
        assert (
            db.scalar(select(func.count()).select_from(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
            == 0
        )
        assert db.get(Game, planted["game_id"]) is None
        assert db.scalar(select(func.count()).select_from(BoxScoreLinePlayer).where(BoxScoreLinePlayer.game_id == planted["game_id"])) == 0
        assert db.get(Tournament, planted["playoff_id"]) is None
        assert db.scalar(select(func.count()).select_from(Tournament).where(Tournament.league_id == league_id)) == 0
        assert db.get(RelegationRule, planted["rule_id"]) is None
        assert db.get(BerthRecipe, planted["recipe_id"]) is None
        assert db.get(QualifierSpot, planted["spot_id"]) is None
        assert db.scalar(select(func.count()).select_from(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.league_id == league_id)) == 0
        assert db.scalar(select(func.count()).select_from(SeasonAward).where(SeasonAward.league_id == league_id)) == 0
        assert db.scalar(select(func.count()).select_from(RecordBookEntry).where(RecordBookEntry.league_id == league_id)) == 0
        assert db.scalar(select(func.count()).select_from(RecordBreakEvent).where(RecordBreakEvent.league_id == league_id)) == 0

        for team_id in planted["team_ids"]:
            team = db.get(Team, team_id)
            assert team is not None
            assert team.league_id is None
            assert team.subleague_id is None
            assert team.division_id is None

        player = db.get(Player, planted["player_id"])
        assert player is not None
        assert player.team_id == planted["team_ids"][0]
        assert player.player_status == "pro"
        stats = db.get(PlayerSeasonStats, planted["stats_id"])
        assert stats is not None
        assert stats.hr == 7
        assert stats.team_id == planted["team_ids"][0]
        milestone = db.get(PlayerMilestone, planted["milestone_id"])
        assert milestone is not None
        assert milestone.league_id is None
        assert milestone.game_id is None
        history = db.get(TeamSeasonHistory, planted["history_id"])
        assert history is not None
        assert history.league_id is None
        assert history.team_id == planted["team_ids"][0]
        assert db.get(Tournament, planted["host_id"]) is not None
    finally:
        db.close()


def test_optional_dissolve_sends_players_to_free_agency() -> None:
    reset_database()
    _set_phase("offseason")
    league = _create_league(name="Dissolve Fold League", abbreviation="DSF")
    league_id = league["id"]
    planted = _plant_competition(league_id)

    response = client.delete(f"/api/leagues/{league_id}", params={"dissolve_clubs": True})
    assert response.status_code == 200, response.text
    assert response.json()["dissolve_clubs"] is True

    listed = client.get("/api/leagues")
    assert league_id not in {row["id"] for row in listed.json()}

    db = SessionLocal()
    try:
        assert db.get(League, league_id) is None
        assert db.get(Tournament, planted["playoff_id"]) is None
        assert db.get(Game, planted["game_id"]) is None
        assert db.get(RelegationRule, planted["rule_id"]) is None
        for team_id in planted["team_ids"]:
            assert db.get(Team, team_id) is None
        player = db.get(Player, planted["player_id"])
        assert player is not None
        assert player.team_id is None
        assert player.is_active is True
        assert player.player_status == "free_agent"
        stats = db.get(PlayerSeasonStats, planted["stats_id"])
        assert stats is not None
        assert stats.hr == 7
        assert stats.team_id is None
        assert stats.player_id == player.id
    finally:
        db.close()


def test_in_season_delete_is_409() -> None:
    reset_database()
    _set_phase("offseason")
    league = _create_league(name="In Season Fold League", abbreviation="ISF")
    league_id = league["id"]
    _set_phase("league")

    preview = client.get(f"/api/leagues/{league_id}/delete-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_delete"] is False
    assert "offseason" in preview.json()["blocked_reason"].lower()
    assert "mid-season" in preview.json()["blocked_reason"].lower()

    response = client.delete(f"/api/leagues/{league_id}")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert "offseason" in detail.lower()
    assert "mid-season" in detail.lower()

    still_there = client.get(f"/api/leagues/{league_id}")
    assert still_there.status_code == 200
    assert still_there.json()["team_count"] == 4
    listed = client.get("/api/leagues")
    assert league_id in {row["id"] for row in listed.json()}


def test_last_league_delete_is_409() -> None:
    reset_database()
    _set_phase("offseason")
    leagues = client.get("/api/leagues")
    assert leagues.status_code == 200
    rows = leagues.json()
    assert len(rows) >= 2
    keeper_id = rows[0]["id"]
    for row in rows[1:]:
        removed = client.delete(f"/api/leagues/{row['id']}")
        assert removed.status_code == 200, removed.text

    preview = client.get(f"/api/leagues/{keeper_id}/delete-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["is_last_league"] is True
    assert preview.json()["can_delete"] is False
    assert "last remaining league" in preview.json()["blocked_reason"].lower()

    blocked = client.delete(f"/api/leagues/{keeper_id}")
    assert blocked.status_code == 409, blocked.text
    assert "last remaining league" in blocked.json()["detail"].lower()

    db = SessionLocal()
    try:
        remaining = db.scalar(select(func.count()).select_from(League))
        assert remaining == 1
        assert db.get(League, keeper_id) is not None
        assert db.scalar(select(func.count()).select_from(Team).where(Team.league_id == keeper_id)) >= 1
    finally:
        db.close()


def test_directory_hides_deleted_league_and_other_promo_rules_stay() -> None:
    reset_database()
    _set_phase("offseason")
    league = _create_league(name="Directory Fold League", abbreviation="DIR")
    league_id = league["id"]
    db = SessionLocal()
    try:
        untouched = db.scalar(
            select(RelegationRule.id).where(
                RelegationRule.from_league_id != league_id,
                RelegationRule.to_league_id != league_id,
            )
        )
    finally:
        db.close()

    response = client.delete(f"/api/leagues/{league_id}")
    assert response.status_code == 200, response.text
    names = {row["name"] for row in client.get("/api/leagues").json()}
    assert "Directory Fold League" not in names

    if untouched is not None:
        db = SessionLocal()
        try:
            assert db.get(RelegationRule, untouched) is not None
            assert (
                db.scalar(
                    select(func.count()).select_from(RelegationRule).where(
                        or_(RelegationRule.from_league_id == league_id, RelegationRule.to_league_id == league_id)
                    )
                )
                == 0
            )
        finally:
            db.close()
