"""SIM-544: league Level leaves the product surface; list sorts by name."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import League
from backend.seed import reset_database


client = TestClient(app)


def _csv(*, include_level: bool) -> str:
    if include_level:
        header = "league_name,abbreviation,region,type,level,uses_dh,schedule_type,total_games,games_vs_div,games_vs_subleague,games_vs_other"
        row = "CSV Level League,CLL,Europe,Club,1,true,total_games,12,,,"
    else:
        header = "league_name,abbreviation,region,type,uses_dh,schedule_type,total_games,games_vs_div,games_vs_subleague,games_vs_other"
        row = "CSV No Level League,CNL,Europe,Club,true,total_games,12,,,"
    return "\n".join(
        [
            header,
            row,
            "",
            "subleague_name,division_name",
            "Main,Main",
            "",
            "team_name,nick_name,abbreviation,subleague,division,country,logo_file,color1,color2",
            "Paris,Lights,PAR,Main,Main,France,,0f172a,22d3ee",
            "Berlin,Bears,BER,Main,Main,Germany,,0f172a,22d3ee",
        ]
    )


def test_league_list_defaults_to_name_order() -> None:
    reset_database()
    rows = client.get("/api/leagues").json()
    names = [row["name"] for row in rows]
    assert names == sorted(names)


def test_create_and_patch_league_without_level() -> None:
    reset_database()
    created = client.post(
        "/api/leagues",
        json={
            "name": "No Level League",
            "abbreviation": "NLL",
            "region": "Europe",
            "uses_dh": True,
            "schedule": {"config_type": "total_games", "total_games": 12},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {
                    "name": "Paris",
                    "nick_name": "Lights",
                    "abbreviation": "PAR",
                    "country": "France",
                    "subleague": "Main",
                    "division": "Main",
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    patched = client.patch(
        f"/api/leagues/{league_id}",
        json={"name": "No Level League Renamed", "prestige": 8},
    )
    assert patched.status_code == 200, patched.text
    detail = client.get(f"/api/leagues/{league_id}").json()
    assert detail["name"] == "No Level League Renamed"
    assert detail["prestige"] == 8


def test_csv_import_accepts_level_column_or_omits_it() -> None:
    reset_database()
    with_level = client.post("/api/leagues/import-csv", json={"csv_text": _csv(include_level=True)})
    assert with_level.status_code == 200, with_level.text
    without_level = client.post("/api/leagues/import-csv", json={"csv_text": _csv(include_level=False)})
    assert without_level.status_code == 200, without_level.text

    db = SessionLocal()
    try:
        named = {
            row.name: row.level
            for row in db.query(League).filter(League.name.in_(["CSV Level League", "CSV No Level League"]))
        }
        assert named["CSV Level League"] == "1"
        assert named["CSV No Level League"] in {None, "", "None"}
    finally:
        db.close()
