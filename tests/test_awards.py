"""SIM-234: season awards — persist at season end, almanac, API, news."""

from __future__ import annotations

from sqlalchemy import select, text

from backend.awards import (
    AWARD_FORMULA_DOCS,
    _Candidate,
    _compute_award_winners,
    list_league_awards,
    list_player_awards,
)
from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.enums import SeasonAwardType
from backend.models import (
    Base,
    LeagueSeasonAlmanac,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    SeasonAward,
    SimulationResult,
    Team,
)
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


def _seed_award_league(db):
    league = create_league_from_payload(
        db,
        {
            "name": "Awards League",
            "abbreviation": "AWD",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 4},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "Alpha", "nick_name": "Aces", "abbreviation": "ALA", "country": "Germany", "city": "Berlin"},
                {"name": "Beta", "nick_name": "Bats", "abbreviation": "BET", "country": "Germany", "city": "Munich"},
            ],
        },
    )
    teams = db.scalars(select(Team).where(Team.league_id == league.id)).all()
    teams[0].wins, teams[0].losses = 3, 1
    teams[1].wins, teams[1].losses = 1, 3

    slugger = Player(
        name="Slugger One",
        team_id=teams[0].id,
        position="1B",
        age=22,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
    )
    pitcher = Player(
        name="Ace Arm",
        team_id=teams[0].id,
        position="SP",
        age=24,
        debut_age=21,
        peak_age=29,
        bats="R",
        throws="R",
    )
    catcher = Player(
        name="Glove Guy",
        team_id=teams[1].id,
        position="C",
        age=27,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
    )
    db.add_all([slugger, pitcher, catcher])
    db.flush()
    db.add_all(
        [
            PlayerSeasonStats(
                player_id=slugger.id,
                season=2000,
                team_id=teams[0].id,
                games=4,
                pa=20,
                ab=18,
                hits=9,
                hr=3,
                rbi=8,
                bb=2,
                so=2,
                sb=1,
                errors=0,
                avg=0.500,
                obp=0.550,
                slg=0.900,
                ops=1.450,
                ops_plus=180,
            ),
            PlayerSeasonStats(
                player_id=pitcher.id,
                season=2000,
                team_id=teams[0].id,
                games=4,
                gs=4,
                ip=20.0,
                w=3,
                l=0,
                so=24,
                er=4,
                h=12,
                bb=3,
                era=1.80,
                whip=0.75,
                era_plus=160,
            ),
            PlayerSeasonStats(
                player_id=catcher.id,
                season=2000,
                team_id=teams[1].id,
                games=4,
                pa=16,
                ab=14,
                hits=3,
                hr=0,
                rbi=1,
                bb=2,
                so=4,
                errors=0,
                avg=0.214,
                obp=0.312,
                slg=0.286,
                ops=0.598,
                ops_plus=85,
            ),
        ]
    )
    db.commit()
    return league, teams, slugger, pitcher, catcher


def test_season_end_writes_awards_and_almanac() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league, _teams, slugger, pitcher, _catcher = _seed_award_league(db)
        result = process_season_end(2000, db)
        db.commit()

        assert league.id in result["award_leagues"]
        awards = db.scalars(select(SeasonAward).where(SeasonAward.league_id == league.id)).all()
        types = {row.award_type for row in awards}
        assert SeasonAwardType.MVP in types
        assert SeasonAwardType.CY_YOUNG in types
        assert SeasonAwardType.ROTY in types
        assert SeasonAwardType.GOLD_GLOVE in types
        assert SeasonAwardType.SILVER_SLUGGER in types

        mvp = next(row for row in awards if row.award_type == SeasonAwardType.MVP)
        assert mvp.player_id == slugger.id
        assert mvp.team_id is not None
        assert "score" in (mvp.formula_snapshot or {})

        cy = next(row for row in awards if row.award_type == SeasonAwardType.CY_YOUNG)
        assert cy.player_id == pitcher.id

        almanac = db.scalar(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.league_id == league.id))
        assert almanac is not None
        assert len(almanac.payload.get("awards") or []) >= 3
        assert any(item["award_type"] == SeasonAwardType.MVP for item in almanac.payload["awards"])

        news_rows = db.scalars(
            select(SimulationResult).where(SimulationResult.result_type == "season_awards")
        ).all()
        assert len(news_rows) == 1
        assert "awards announced" in news_rows[0].headline.lower()
    finally:
        db.close()


def test_awards_api_and_player_profile() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league, _teams, slugger, _pitcher, _catcher = _seed_award_league(db)
        process_season_end(2000, db)
        db.commit()
        player_awards = list_player_awards(db, player_id=slugger.id)
        assert player_awards
        league_awards = list_league_awards(db, league_id=league.id, season=2000)
        assert league_awards
    finally:
        db.close()

    client = TestClient(app)
    formulas = client.get("/api/awards/formulas")
    assert formulas.status_code == 200
    body = formulas.json()
    assert len(body["awards"]) == len(AWARD_FORMULA_DOCS)

    response = client.get(f"/api/awards/league/{league.id}/season/2000")
    assert response.status_code == 200
    payload = response.json()
    assert payload["league_name"] == "Awards League"
    assert any(row["award_type"] == SeasonAwardType.MVP for row in payload["awards"])
    assert "mvp" in payload["formulas"]

    almanac = client.get(f"/api/almanac/league/{league.id}/season/2000")
    assert almanac.status_code == 200
    assert any(row["award_type"] == SeasonAwardType.MVP for row in almanac.json().get("awards") or [])

    player = client.get(f"/api/players/{slugger.id}")
    assert player.status_code == 200
    assert any(row["award_type"] == SeasonAwardType.MVP for row in player.json().get("awards") or [])

    news = client.get("/api/news?limit=50")
    assert news.status_code == 200
    assert any(item.get("type") == "season_awards" for item in news.json())


class _Lite:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


def _award_candidate(player_id: int, position: str, *, defense: int = 50, **stats):
    defaults = dict(
        pa=80,
        ip=0,
        ops_plus=100,
        era_plus=100,
        hr=1,
        rbi=4,
        sb=0,
        w=0,
        l=0,
        so=0,
        whip=1.2,
        errors=0,
    )
    defaults.update(stats)
    return _Candidate(
        player=_Lite(id=player_id, position=position, name=f"P{player_id}", is_two_way=False),
        stats=_Lite(**defaults),
        team_id=1,
        final_standing=1,
        defense=defense,
        is_rookie=False,
    )


def test_outfield_slots_pitcher_dh_and_prestige_order() -> None:
    """UAT: 3 OF Gold Gloves (one CF), 2 OF Silver Sluggers, P is GG only, DH is SS only."""
    cf = _award_candidate(1, "CF", defense=40, ops_plus=110, pa=80)
    lf = _award_candidate(2, "LF", defense=95, ops_plus=160, pa=80)
    rf = _award_candidate(3, "RF", defense=85, ops_plus=140, pa=80)
    extra = _award_candidate(4, "LF", defense=75, ops_plus=90, pa=80)
    pitcher = _award_candidate(5, "SP", defense=99, pa=2, ip=40, era_plus=150, w=8, so=40, whip=0.9)
    dh = _award_candidate(6, "DH", defense=99, ops_plus=170, pa=80)
    catcher = _award_candidate(7, "C", defense=70, ops_plus=120, pa=80)
    first = _award_candidate(8, "1B", defense=60, ops_plus=115, pa=80)
    short = _award_candidate(9, "SS", defense=80, ops_plus=112, pa=80)
    third = _award_candidate(10, "3B", defense=65, ops_plus=111, pa=80)

    winners = _compute_award_winners(
        [cf, lf, rf, extra, pitcher, dh, catcher, first, short, third],
        min_pa=50,
        min_ip=10,
    )
    by_type: dict[str, list[dict]] = {}
    for row in winners:
        by_type.setdefault(row["award_type"], []).append(row)

    gg = by_type[SeasonAwardType.GOLD_GLOVE]
    ss = by_type[SeasonAwardType.SILVER_SLUGGER]
    gg_of = [row for row in gg if row["position"] == "OF"]
    ss_of = [row for row in ss if row["position"] == "OF"]
    assert [row["position"] for row in gg if row["position"] == "CF"] == ["CF"]
    assert gg[next(i for i, row in enumerate(gg) if row["position"] == "CF")]["player_id"] == cf.player.id
    assert len(gg_of) == 2
    assert {row["player_id"] for row in gg_of} == {lf.player.id, rf.player.id}
    assert extra.player.id not in {row["player_id"] for row in gg}
    assert len(ss_of) == 2
    assert {row["player_id"] for row in ss_of} == {lf.player.id, rf.player.id}
    assert any(row["position"] == "P" and row["player_id"] == pitcher.player.id for row in gg)
    assert all(row["player_id"] != pitcher.player.id for row in ss)
    assert any(row["position"] == "DH" and row["player_id"] == dh.player.id for row in ss)
    assert all(row["player_id"] != dh.player.id for row in gg)

    assert [row["position"] for row in ss] == ["C", "1B", "SS", "3B", "OF", "OF", "DH"]
    assert [row["position"] for row in gg] == ["P", "C", "1B", "SS", "3B", "CF", "OF", "OF"]
    types = [row["award_type"] for row in winners]
    assert types[:2] == [SeasonAwardType.MVP, SeasonAwardType.CY_YOUNG]
    ss_at = [index for index, award_type in enumerate(types) if award_type == SeasonAwardType.SILVER_SLUGGER]
    gg_at = [index for index, award_type in enumerate(types) if award_type == SeasonAwardType.GOLD_GLOVE]
    assert max(ss_at) < min(gg_at)
    assert list(AWARD_FORMULA_DOCS) == [
        SeasonAwardType.MVP,
        SeasonAwardType.CY_YOUNG,
        SeasonAwardType.ROTY,
        SeasonAwardType.SILVER_SLUGGER,
        SeasonAwardType.GOLD_GLOVE,
    ]


def test_published_awards_sort_by_prestige_and_unique_of_slots() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league, teams, _slugger, pitcher, _catcher = _seed_award_league(db)
        center = Player(
            name="Center One",
            team_id=teams[0].id,
            position="CF",
            age=28,
            debut_age=22,
            peak_age=29,
            bats="L",
            throws="L",
        )
        left = Player(
            name="Left One",
            team_id=teams[0].id,
            position="LF",
            age=29,
            debut_age=22,
            peak_age=29,
            bats="R",
            throws="R",
        )
        right = Player(
            name="Right One",
            team_id=teams[1].id,
            position="RF",
            age=30,
            debut_age=22,
            peak_age=29,
            bats="R",
            throws="R",
        )
        corner = Player(
            name="Corner Extra",
            team_id=teams[1].id,
            position="LF",
            age=31,
            debut_age=22,
            peak_age=29,
            bats="R",
            throws="R",
        )
        dh = Player(
            name="Dh Bat",
            team_id=teams[0].id,
            position="DH",
            age=32,
            debut_age=22,
            peak_age=29,
            bats="R",
            throws="R",
        )
        db.add_all([center, left, right, corner, dh])
        db.flush()
        db.add_all(
            [
                PlayerSkills(player_id=center.id, season=2000, defense=35, overall=40),
                PlayerSkills(player_id=left.id, season=2000, defense=92, overall=70),
                PlayerSkills(player_id=right.id, season=2000, defense=88, overall=70),
                PlayerSkills(player_id=corner.id, season=2000, defense=80, overall=60),
            ]
        )
        def line(player, *, pa, ops_plus, errors=0):
            return PlayerSeasonStats(
                player_id=player.id,
                season=2000,
                team_id=player.team_id,
                games=4,
                pa=pa,
                ab=pa - 2,
                hits=8,
                hr=2,
                rbi=6,
                errors=errors,
                ops_plus=ops_plus,
            )

        db.add_all(
            [
                line(center, pa=20, ops_plus=100),
                line(left, pa=20, ops_plus=170),
                line(right, pa=20, ops_plus=150),
                line(corner, pa=20, ops_plus=90),
                line(dh, pa=20, ops_plus=160),
            ]
        )
        db.commit()
        process_season_end(2000, db)
        db.commit()

        awards = list_league_awards(db, league_id=league.id, season=2000)
        types = [row["award_type"] for row in awards]
        assert types.index(SeasonAwardType.MVP) < types.index(SeasonAwardType.CY_YOUNG)
        ss_at = [i for i, award_type in enumerate(types) if award_type == SeasonAwardType.SILVER_SLUGGER]
        gg_at = [i for i, award_type in enumerate(types) if award_type == SeasonAwardType.GOLD_GLOVE]
        assert max(ss_at) < min(gg_at)

        gg = [row for row in awards if row["award_type"] == SeasonAwardType.GOLD_GLOVE]
        ss = [row for row in awards if row["award_type"] == SeasonAwardType.SILVER_SLUGGER]
        assert sum(1 for row in gg if row["position"] == "CF") == 1
        assert sum(1 for row in gg if row["position"] == "OF") == 2
        assert sum(1 for row in ss if row["position"] == "OF") == 2
        assert next(row for row in gg if row["position"] == "CF")["player_id"] == center.id
        assert any(row["position"] == "P" and row["player_id"] == pitcher.id for row in gg)
        assert all(row["player_id"] != pitcher.id for row in ss)
        assert any(row["position"] == "DH" and row["player_id"] == dh.id for row in ss)
        assert all(row["player_id"] != dh.id for row in gg)
        keys = db.scalars(select(SeasonAward.slot_key).where(SeasonAward.league_id == league.id)).all()
        assert len(keys) == len(set(keys))
        mvp = next(row for row in awards if row["award_type"] == SeasonAwardType.MVP)
        assert mvp["formula_snapshot"]["formula_version"] == 2
    finally:
        db.close()
