"""SIM-307: Commissioner-authored rival pairs. Not derived from results."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, RivalPair, Team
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


def _seed_clubs() -> tuple[int, int, int]:
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Rivalry League",
                "abbreviation": "RVL",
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
                    {
                        "name": "Gamma",
                        "nick_name": "Gloves",
                        "abbreviation": "GAM",
                        "country": "Germany",
                        "city": "Hamburg",
                    },
                ],
            },
        )
        clubs = list(
            db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.name)).all()
        )
        assert len(clubs) == 3
        assert {club.division_id for club in clubs} == {clubs[0].division_id}
        db.commit()
        by_name = {club.name: club.id for club in clubs}
        return by_name["Alpha"], by_name["Beta"], by_name["Gamma"]
    finally:
        db.close()


def _pair_count() -> int:
    db = SessionLocal()
    try:
        return int(db.scalar(select(func.count()).select_from(RivalPair)) or 0)
    finally:
        db.close()


def test_same_division_clubs_have_no_rival_until_the_commissioner_authors_one() -> None:
    _wipe()
    alpha_id, beta_id, gamma_id = _seed_clubs()

    before = client.get(f"/api/teams/{alpha_id}/profile")
    assert before.status_code == 200, before.text
    assert before.json()["rivals"]["status"] == "live"
    assert before.json()["rivals"]["items"] == []
    assert _pair_count() == 0

    created = client.post(f"/api/teams/{alpha_id}/rivals", json={"rival_team_id": beta_id})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["already_authored"] is False
    assert body["rival"]["team_id"] == beta_id
    assert body["rival"]["display_name"] == "Beta Bats"
    assert _pair_count() == 1

    repeated = client.post(f"/api/teams/{beta_id}/rivals", json={"rival_team_id": alpha_id})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["already_authored"] is True
    assert repeated.json()["pair_id"] == body["pair_id"]
    assert _pair_count() == 1

    alpha = client.get(f"/api/teams/{alpha_id}/profile").json()["rivals"]["items"]
    beta = client.get(f"/api/teams/{beta_id}/profile").json()["rivals"]["items"]
    gamma = client.get(f"/api/teams/{gamma_id}/profile").json()["rivals"]
    assert [row["team_id"] for row in alpha] == [beta_id]
    assert [row["display_name"] for row in beta] == ["Alpha Aces"]
    assert gamma["status"] == "live"
    assert gamma["items"] == []

    self_rival = client.post(f"/api/teams/{alpha_id}/rivals", json={"rival_team_id": alpha_id})
    assert self_rival.status_code == 400, self_rival.text
    missing = client.post(f"/api/teams/{alpha_id}/rivals", json={"rival_team_id": 999999})
    assert missing.status_code == 404, missing.text

    removed = client.delete(f"/api/teams/{beta_id}/rivals/{alpha_id}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] is True
    assert _pair_count() == 0
    assert client.get(f"/api/teams/{alpha_id}/profile").json()["rivals"]["items"] == []
    assert client.get(f"/api/teams/{beta_id}/profile").json()["rivals"]["items"] == []

    gone = client.delete(f"/api/teams/{alpha_id}/rivals/{beta_id}")
    assert gone.status_code == 404, gone.text


def test_national_teams_are_refused_and_relocation_keeps_the_pair() -> None:
    _wipe()
    alpha_id, beta_id, _gamma_id = _seed_clubs()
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
        db.commit()
        assert is_national_team(nation)
        nation_id = nation.id
    finally:
        db.close()

    skipped = client.post(f"/api/teams/{nation_id}/rivals", json={"rival_team_id": alpha_id})
    assert skipped.status_code == 400, skipped.text
    assert "National" in skipped.json()["detail"]
    cross = client.post(f"/api/teams/{alpha_id}/rivals", json={"rival_team_id": nation_id})
    assert cross.status_code == 400, cross.text
    assert _pair_count() == 0

    national_profile = client.get(f"/api/teams/{nation_id}/profile")
    assert national_profile.status_code == 200, national_profile.text
    assert national_profile.json()["rivals"]["status"] == "n/a"
    assert national_profile.json()["rivals"]["items"] == []

    authored = client.post(f"/api/teams/{alpha_id}/rivals", json={"rival_team_id": beta_id})
    assert authored.status_code == 200, authored.text

    relocated = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": alpha_id,
            "name": "Cologne",
            "nick_name": "Harbor",
            "abbreviation": "COL",
            "country": "Germany",
            "city": "Cologne",
            "acknowledge_mid_season": True,
        },
    )
    assert relocated.status_code == 200, relocated.text
    assert relocated.json()["franchise_id"] == alpha_id

    profile = client.get(f"/api/teams/{alpha_id}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert body["header"]["city"] == "Cologne"
    assert [row["team_id"] for row in body["rivals"]["items"]] == [beta_id]
    other = client.get(f"/api/teams/{beta_id}/profile").json()["rivals"]["items"]
    assert other[0]["team_id"] == alpha_id
    assert other[0]["display_name"] == "Cologne Harbor"
    assert _pair_count() == 1


def test_rivalry_wizard_lives_on_the_team_editor() -> None:
    """Homepage lists rivals. Add and Remove stay on the team editor."""
    root = Path(__file__).resolve().parents[1]
    homepage = (root / "frontend" / "src" / "pages" / "TeamDetail.jsx").read_text(encoding="utf-8")
    editor = (root / "frontend" / "src" / "pages" / "EntityEdit.jsx").read_text(encoding="utf-8")
    wizard = (root / "frontend" / "src" / "components" / "RivalryEditor.jsx").read_text(encoding="utf-8")

    assert "Add rivalry" not in homepage
    assert "Name a rival club" not in homepage
    assert "Remove rivalry" not in homepage
    assert ">Rivals<" in homepage
    assert "RivalryEditor" in editor
    assert "is_national" in editor
    assert "Add rivalry" in wizard
    assert "Name a rival club" in wizard
    assert "Remove rivalry" in wizard
