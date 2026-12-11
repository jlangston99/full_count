"""SIM-343 / SIM-429: Team season timeline — league GB, event placement, XII (nationals only)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
from backend.wbl import FAMILY_KEY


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
                "name": "Timeline League",
                "abbreviation": "TML",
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
        club, rival = teams[0], teams[1]
        for year, club_wl, rival_wl, standing in (
            (2000, (95, 67), (88, 74), 1),
            (2001, (82, 80), (95, 67), 2),
            (2003, (70, 92), (100, 62), 2),
        ):
            db.add(
                TeamSeasonHistory(
                    team_id=club.id,
                    season=year,
                    league_id=league.id,
                    division_id=club.division_id,
                    wins=club_wl[0],
                    losses=club_wl[1],
                    final_standing=standing,
                )
            )
            db.add(
                TeamSeasonHistory(
                    team_id=rival.id,
                    season=year,
                    league_id=league.id,
                    division_id=rival.division_id,
                    wins=rival_wl[0],
                    losses=rival_wl[1],
                    final_standing=1 if standing != 1 else 2,
                )
            )

        playoffs = Tournament(
            name="Timeline League Playoffs",
            season=2001,
            type="postseason_i",
            phase="postseason",
            status="complete",
            league_id=league.id,
        )
        db.add(playoffs)
        db.flush()
        stage = TournamentStage(
            tournament_id=playoffs.id,
            stage_number=1,
            name="Finals",
            format="single_elim",
            status="complete",
        )
        db.add(stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=playoffs.id,
                stage_id=stage.id,
                team_id=club.id,
                status="champion",
                seed=1,
            )
        )

        # Even if a club were wrongly entered in WBL history, XII mode stays omitted.
        xii = Tournament(
            name="Big XII Tables I",
            season=2002,
            type="wbl",
            phase="intl_phase_i",
            status="complete",
            family_key=FAMILY_KEY,
            family_tier=1,
        )
        db.add(xii)
        db.flush()
        xii_stage = TournamentStage(
            tournament_id=xii.id,
            stage_number=1,
            name="Table",
            format="round_robin",
            status="complete",
        )
        db.add(xii_stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=xii.id,
                stage_id=xii_stage.id,
                team_id=club.id,
                status="active",
                seed=4,
            )
        )
        db.commit()
        return club.id
    finally:
        db.close()


def _seed_national_with_xii() -> int:
    db = SessionLocal()
    try:
        nation = Team(
            name="Japan",
            nick_name="",
            abbreviation="JPN",
            country="Japan",
            city="Tokyo",
            league_id=None,
        )
        db.add(nation)
        db.flush()
        xii = Tournament(
            name="Big XII Tables I",
            season=2002,
            type="wbl",
            phase="intl_phase_i",
            status="complete",
            family_key=FAMILY_KEY,
            family_tier=1,
            team_source="national",
        )
        db.add(xii)
        db.flush()
        xii_stage = TournamentStage(
            tournament_id=xii.id,
            stage_number=1,
            name="Table",
            format="round_robin",
            status="complete",
        )
        db.add(xii_stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=xii.id,
                stage_id=xii_stage.id,
                team_id=nation.id,
                status="active",
                seed=4,
            )
        )
        db.commit()
        return nation.id
    finally:
        db.close()


def test_team_timeline_modes_include_gb_and_placement_not_xii_for_clubs() -> None:
    _wipe()
    team_id = _seed_club()

    response = client.get(f"/api/teams/{team_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    modes = {mode["key"]: mode for mode in body["modes"]}

    assert "league" in modes
    league_points = modes["league"]["points"]
    assert [row["season"] for row in league_points] == [2000, 2001, 2003]
    assert league_points[0]["value"] == 0
    assert league_points[1]["value"] > 0
    assert modes["league"]["higher_is_better"] is False

    assert modes["playoffs"]["points"][0]["value"] == 1
    assert modes["playoffs"]["points"][0]["season"] == 2001

    assert "xii" not in modes
    assert "xxi" not in modes


def test_team_timeline_national_includes_xii() -> None:
    _wipe()
    nation_id = _seed_national_with_xii()

    response = client.get(f"/api/teams/{nation_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    modes = {mode["key"]: mode for mode in body["modes"]}

    assert modes["xii"]["label"] == "XII"
    assert modes["xii"]["points"][0]["value"] == 1
    assert modes["xii"]["points"][0]["season"] == 2002
    assert "xxi" not in modes


def test_team_timeline_national_tournament_mode_keeps_copa_skipped_year_points() -> None:
    """SIM-473 UAT: Copa America appears under `tournaments` and skips 2002."""
    _wipe()
    db = SessionLocal()
    try:
        nation = Team(
            name="Argentina",
            nick_name="",
            abbreviation="ARG",
            country="Argentina",
            league_id=None,
        )
        db.add(nation)
        db.flush()
        for season in (2001, 2003):
            tournament = Tournament(
                name="Copa America",
                season=season,
                type="international",
                phase="intl_phase_ii",
                status="complete",
                team_source="national",
            )
            db.add(tournament)
            db.flush()
            final = TournamentStage(
                tournament_id=tournament.id,
                stage_number=1,
                name="Final",
                format="single_elim",
                status="complete",
            )
            db.add(final)
            db.flush()
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=final.id,
                    team_id=nation.id,
                    status="champion",
                )
            )
        db.commit()
        nation_id = nation.id
    finally:
        db.close()

    response = client.get(f"/api/teams/{nation_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    modes = {mode["key"]: mode for mode in body["modes"]}

    # National-team events are bucketed into `tournaments`; the chart's
    # continuous-path helper treats this mode key as skipped-year safe.
    assert modes["tournaments"]["label"] == "Tournaments"
    assert [row["season"] for row in modes["tournaments"]["points"]] == [2001, 2003]
    assert all(row["category"] == "regional" for row in modes["tournaments"]["points"])
    assert body["is_national"] is True
