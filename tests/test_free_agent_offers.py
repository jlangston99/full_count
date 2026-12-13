"""SIM-515: free-agent offers, payroll bands, API exposure, and save repair."""

from __future__ import annotations

import random
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import FreeAgentOffer, League
from backend.sim.free_agent_offers import (
    FreeAgentOfferNotFound,
    create_or_replace_offer,
    get_offer,
    list_offers_for_player,
    list_offers_for_season,
    normalize_offer_terms,
    offer_to_dict,
    payroll_band_for_prestige,
    payroll_context_for_team,
)
from backend.sim.free_agency import query_free_agents, run_free_agency
from backend.sim.parallel_day import _repair_snapshot_schema
from tests.test_free_agency import SEASON, _one_club, _park, _player, _stock

client = TestClient(app)


def _free_agent(db, name: str, overall: int, *, status: str = "free_agent", team_id=None):
    player = _player(db, name, "SS", overall, status=status, team_id=team_id)
    return player


def test_offer_terms_derive_total_and_exact_total_only_aav() -> None:
    assert normalize_offer_terms(4, aav=2_000_000) == (4, 2_000_000, 8_000_000)
    assert normalize_offer_terms(4, total=8_000_000) == (4, 2_000_000, 8_000_000)
    assert normalize_offer_terms(2, aav=3_000_000, total=6_000_000) == (
        2,
        3_000_000,
        6_000_000,
    )


@pytest.mark.parametrize(
    ("years", "aav", "total", "match"),
    [
        (0, 1_000_000, None, "years"),
        (9, 1_000_000, None, "years"),
        (1.5, 1_000_000, None, "years"),
        (True, 1_000_000, None, "years"),
        (4, 499_999, None, "aav"),
        (4, 40_000_001, None, "aav"),
        (4, 1_000_000.0, None, "aav"),
        (4, True, None, "aav"),
        (4, "1M", None, "aav"),
        (4, None, 1_000_001, "divide"),
        (4, 1_000_000, 5_000_000, "years [*] aav"),
        (4, None, None, "aav or total"),
    ],
)
def test_offer_terms_reject_invalid_values(years, aav, total, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        normalize_offer_terms(years, aav=aav, total=total)


@pytest.mark.parametrize(
    ("prestige", "key", "min_payroll", "max_payroll", "max_aav"),
    [
        (1, "small", 0, 50_000_000, 10_000_000),
        (3, "small", 0, 50_000_000, 10_000_000),
        (4, "middle", 25_000_000, 100_000_000, 15_000_000),
        (6, "middle", 25_000_000, 100_000_000, 15_000_000),
        (7, "large", 100_000_000, 300_000_000, 30_000_000),
        (8, "large", 100_000_000, 300_000_000, 30_000_000),
        (9, "elite", 200_000_000, 1_000_000_000, 50_000_000),
        (10, "elite", 200_000_000, 1_000_000_000, 50_000_000),
        (None, "middle", 25_000_000, 100_000_000, 15_000_000),
        (0, "middle", 25_000_000, 100_000_000, 15_000_000),
        (11, "middle", 25_000_000, 100_000_000, 15_000_000),
    ],
)
def test_payroll_band_boundaries(
    prestige,
    key: str,
    min_payroll: int,
    max_payroll: int,
    max_aav: int,
) -> None:
    band = payroll_band_for_prestige(prestige)
    assert band.key == key
    assert band.min_payroll == min_payroll
    assert band.max_payroll == max_payroll
    assert band.max_aav == max_aav


def test_create_replace_round_trips_and_payroll_context_sums_once() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        league.prestige = 7
        first = _free_agent(db, f"First {token}", 80)
        second = _free_agent(db, f"Second {token}", 70)
        _park(db, {team.id}, {first.id, second.id})

        offer = create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=first.id,
            season=SEASON,
            years=4,
            aav=20_000_000,
        )
        assert offer_to_dict(offer) == {
            "id": offer.id,
            "team_id": team.id,
            "player_id": first.id,
            "season": SEASON,
            "years": 4,
            "aav": 20_000_000,
            "total": 80_000_000,
            "payroll_band": "large",
        }

        revised = create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=first.id,
            season=SEASON,
            years=5,
            total=40_000_000,
        )
        assert revised.id == offer.id
        assert revised.aav == 8_000_000
        assert revised.total_value == 40_000_000
        assert db.scalar(select(FreeAgentOffer).where(FreeAgentOffer.id == offer.id))
        db.expire_all()
        assert get_offer(
            db, team_id=team.id, player_id=first.id, season=SEASON
        ).total_value == 40_000_000

        create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=second.id,
            season=SEASON,
            years=2,
            aav=6_000_000,
        )
        context = payroll_context_for_team(db, team.id, SEASON)
        assert context["payroll_band"] == "large"
        assert context["max_aav"] == 30_000_000
        assert context["offered_aav"] == 14_000_000
        assert [row.id for row in list_offers_for_season(db, SEASON)] == [
            revised.id,
            get_offer(
                db, team_id=team.id, player_id=second.id, season=SEASON
            ).id,
        ]
        assert len(list_offers_for_player(db, first.id, season=SEASON)) == 1
    finally:
        db.rollback()
        db.close()


def test_offer_target_validation_and_not_found() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _, team = _one_club(db, token)
        signed = _free_agent(db, f"Signed {token}", 70, status="pro", team_id=team.id)
        amateur = _free_agent(db, f"Amateur {token}", 70, status="amateur")
        retired = _free_agent(db, f"Retired {token}", 70)
        retired.is_active = False
        retired.player_status = "retired"
        _park(db, {team.id}, {signed.id, amateur.id, retired.id})
        db.flush()

        for player, message in (
            (signed, "unsigned"),
            (amateur, "free agent"),
            (retired, "active"),
        ):
            with pytest.raises(ValueError, match=message):
                create_or_replace_offer(
                    db,
                    team_id=team.id,
                    player_id=player.id,
                    season=SEASON,
                    years=1,
                    aav=1_000_000,
                )
        with pytest.raises(ValueError, match="season"):
            create_or_replace_offer(
                db,
                team_id=team.id,
                player_id=amateur.id,
                season=0,
                years=1,
                aav=1_000_000,
            )
        with pytest.raises(FreeAgentOfferNotFound):
            create_or_replace_offer(
                db,
                team_id=team.id,
                player_id=999_999_999,
                season=SEASON,
                years=1,
                aav=1_000_000,
            )
        with pytest.raises(FreeAgentOfferNotFound):
            create_or_replace_offer(
                db,
                team_id=999_999_999,
                player_id=amateur.id,
                season=SEASON,
                years=1,
                aav=1_000_000,
            )
    finally:
        db.rollback()
        db.close()


def test_offer_api_and_free_agent_rows_expose_fa_offers() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        league.prestige = 9
        free_agent = _free_agent(db, f"API {token}", 88)
        _park(db, {team.id}, {free_agent.id})
        db.commit()
        team_id, player_id, team_name = team.id, free_agent.id, team.name
    finally:
        db.close()

    response = client.post(
        "/api/free-agency/offers",
        json={
            "team_id": team_id,
            "player_id": player_id,
            "season": SEASON,
            "years": 3,
            "aav": 12_000_000,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert list(payload) == [
        "id",
        "team_id",
        "player_id",
        "season",
        "years",
        "aav",
        "total",
        "payroll_band",
    ]
    assert payload["total"] == 36_000_000
    assert payload["payroll_band"] == "elite"

    listed = client.get(
        f"/api/free-agency/offers?season={SEASON}&team_id={team_id}&player_id={player_id}"
    )
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["offers"] == [payload]

    payroll = client.get(
        f"/api/free-agency/payroll-band?team_id={team_id}&season={SEASON}"
    )
    assert payroll.status_code == 200
    assert payroll.json()["offered_aav"] == 12_000_000
    assert payroll.json()["max_aav"] == 50_000_000

    rows = client.get(f"/api/players/free-agents?season={SEASON}&limit=2000")
    assert rows.status_code == 200
    row = next(item for item in rows.json()["players"] if item["id"] == player_id)
    assert row["fa_offers"] == [payload]

    detail = client.get(f"/api/players/{player_id}")
    assert detail.status_code == 200
    detail_offers = detail.json()["fa_offers"]
    assert len(detail_offers) == 1
    assert {key: detail_offers[0][key] for key in payload} == payload
    assert detail_offers[0]["team_name"] == team_name
    current = detail.json()["current_contract"]
    assert current["status"] == "unsigned"
    assert current["years"] is None
    assert current["aav"] is None
    assert current["source"] == "none"

    bad = client.post(
        "/api/free-agency/offers",
        json={
            "team_id": team_id,
            "player_id": player_id,
            "season": SEASON,
            "years": 3,
            "aav": 12_000_000,
            "total": 1,
        },
    )
    assert bad.status_code == 400
    missing = client.get(
        f"/api/free-agency/payroll-band?team_id=999999999&season={SEASON}"
    )
    assert missing.status_code == 404


def test_saved_offer_can_beat_higher_overall_and_is_not_mutated() -> None:
    """SIM-516: a money-weighted scrub with a huge offer can beat a star."""
    from backend.sim.free_agent_preferences import (
        PlayerPreferences,
        PreferenceNos,
        PreferenceWeights,
    )

    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _, team = _one_club(db, token)
        _stock(db, team, token, "Utility", missing={"SS"})
        star = _free_agent(db, f"Star {token}", 90)
        scrub = _free_agent(db, f"Scrub {token}", 40)
        money_prefs = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.02,
                money=0.48,
                years=0.02,
                aav=0.44,
                league_prestige=0.02,
                culture=0.02,
            ),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        star.fa_preferences = money_prefs
        scrub.fa_preferences = money_prefs
        _park(db, {team.id}, {star.id, scrub.id})
        offer = create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=scrub.id,
            season=SEASON,
            years=8,
            aav=40_000_000,
        )
        offer_id = offer.id
        db.flush()

        result = run_free_agency(db, SEASON, random.Random(515))
        db.refresh(star)
        db.refresh(scrub)
        saved = db.get(FreeAgentOffer, offer_id)
        assert scrub.team_id == team.id
        assert star.team_id is None
        assert result["from_pool"] == 1
        assert saved is not None
        assert saved.total_value == 320_000_000
        assert saved.aav == 40_000_000
        assert saved.years == 8
    finally:
        db.rollback()
        db.close()


def test_legacy_save_repair_creates_offer_table_and_indexes(tmp_path) -> None:
    legacy = tmp_path / "legacy_offers.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(
            """
            CREATE TABLE leagues (id INTEGER PRIMARY KEY, name VARCHAR(120), prestige INTEGER);
            CREATE TABLE teams (id INTEGER PRIMARY KEY, name VARCHAR(120), league_id INTEGER);
            CREATE TABLE players (
                id INTEGER PRIMARY KEY,
                name VARCHAR(120),
                team_id INTEGER,
                player_status VARCHAR(16),
                is_active BOOLEAN
            );
            """
        )

    _repair_snapshot_schema(legacy)
    with sqlite3.connect(legacy) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "free_agent_offers" in tables
        assert "ix_free_agent_offers_team_season" in indexes
        assert "ix_free_agent_offers_player_season" in indexes
        conn.execute(
            "INSERT INTO free_agent_offers "
            "(team_id, player_id, season, years, aav, total_value, payroll_band) "
            "VALUES (1, 1, 2094, 2, 1000000, 2000000, 'small')"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM free_agent_offers").fetchone()[0] == 1

    import backend.database as database

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_orm_schema_from_metadata()
        indexes = {
            row[1]
            for row in database.engine.connect()
            .execute(__import__("sqlalchemy").text("PRAGMA index_list(free_agent_offers)"))
            .fetchall()
        }
        assert "ix_free_agent_offers_team_season" in indexes
        assert "ix_free_agent_offers_player_season" in indexes
        with database.SessionLocal() as db:
            rows = list(db.scalars(select(FreeAgentOffer)).all())
            assert len(rows) == 1
            assert rows[0].total_value == 2_000_000
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)