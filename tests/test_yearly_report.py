"""SIM-342 / SIM-394: yearly report (madlibs template + CSV appendix + v2 polish)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.almanac import write_league_season_almanac
from backend.models import (
    Base,
    League,
    LeagueSeasonAlmanac,
    Nation,
    Player,
    PlayerSeasonStats,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentEntry,
    TournamentStage,
    YearlyReport,
)
from backend.sim.relegation import process_season_end
from backend.tournament_history import tournament_result_stage_label, tournament_result_stage_number
from backend.yearly_report import (
    _CLUB_CODE_LEGEND,
    _club_year_codes,
    _division_leaders,
    _feature_nation_rows,
    _history_year_window,
    _league_chapter_madlib,
    _league_first_years,
    _nation_csv_and_summaries,
    _nation_year_code,
    _leaders_regular_season_text,
    _record_sort_key,
    _repair_inaugural_league_stamps,
    _season_code_has_result,
    _standings_snapshot,
    _tournament_chapters,
    _wildcard_teams,
    _yearly_report_has_pre_epoch_years,
    _yearly_report_needs_club_codes_rebuild,
    _yearly_report_needs_nation_codes_rebuild,
    _yearly_report_needs_nation_panel_refresh,
    build_yearly_report,
    clubs_csv_text,
    division_accent_colors,
    get_yearly_report,
    nations_csv_text,
    write_yearly_report,
)


def test_division_accent_colors_family_from_league_primary() -> None:
    accents = division_accent_colors("#1d4ed8", "#93c5fd", 4)
    assert len(accents) == 4
    assert len(set(accents)) == 4
    assert all(color.startswith("#") and len(color) == 7 for color in accents)
    assert division_accent_colors(None, "#ffffff", 3) == []
    assert division_accent_colors("#ff0000", None, 1) == [
        division_accent_colors("#ff0000", None, 1)[0]
    ]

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


def _seed_league(db):
    league = create_league_from_payload(
        db,
        {
            "name": "Yearly Report League",
            "abbreviation": "YRL",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 4},
            "subleagues": [{"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]}],
            "teams": [
                {
                    "name": "Alpha",
                    "nick_name": "Aces",
                    "abbreviation": "ALA",
                    "country": "Germany",
                    "city": "Berlin",
                    "subleague": "Main",
                    "division": "East",
                },
                {
                    "name": "Beta",
                    "nick_name": "Bats",
                    "abbreviation": "BET",
                    "country": "Germany",
                    "city": "Munich",
                    "subleague": "Main",
                    "division": "East",
                },
                {
                    "name": "Gamma",
                    "nick_name": "Gulls",
                    "abbreviation": "GAM",
                    "country": "Germany",
                    "city": "Hamburg",
                    "subleague": "Main",
                    "division": "West",
                },
                {
                    "name": "Delta",
                    "nick_name": "Darts",
                    "abbreviation": "DEL",
                    "country": "Germany",
                    "city": "Cologne",
                    "subleague": "Main",
                    "division": "West",
                },
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all())
    teams[0].wins, teams[0].losses = 4, 0
    teams[1].wins, teams[1].losses = 2, 2
    teams[2].wins, teams[2].losses = 3, 1
    teams[3].wins, teams[3].losses = 1, 3
    player = Player(
        name="Report Star",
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
    return league, teams


def test_yearly_report_builds_cover_leagues_and_csv_after_season_end() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, teams = _seed_league(db)
        result = process_season_end(2000, db)
        db.commit()
        assert result.get("yearly_report") is True

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2000))
        assert row is not None

        report = build_yearly_report(db, 2000)
        assert report is not None
        assert report["kind"] == "yearly_report"
        assert report["season"] == 2000
        assert report["template_version"] == "SIM-532-v1"
        assert report["cover"]["season"] == 2000
        assert "Yearbook" in report["cover"]["title"]
        assert report["cover"]["contents"]
        assert report["league_chapters"]
        assert any(chapter.get("text") for chapter in report["league_chapters"])
        assert "nations" in report["csv"]
        assert "clubs" in report["csv"]
        nations_body = nations_csv_text(report)
        assert "Country" in nations_body
        assert "BQ" in nations_body
        clubs_body = clubs_csv_text(report)
        assert "Club" in clubs_body
        assert "DivisionColor" in clubs_body
        assert any(team.abbreviation in clubs_body for team in teams)
    finally:
        db.close()


def test_yearly_report_v2_club_sections_logos_and_insights() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, teams = _seed_league(db)
        # Seed prior seasons so TITLE / FORM / growers fire for Alpha Aces.
        for season in (1998, 1999):
            for index, team in enumerate(teams):
                # Alpha stays #1 (TITLE/FORM); others taper so movers can fire.
                if index == 0:
                    wins, losses, standing = 4, 0, 1
                elif index == 3:
                    wins, losses, standing = 0, 4, 4
                else:
                    wins, losses, standing = max(0, 3 - index), min(4, 1 + index), index + 1
                db.add(
                    TeamSeasonHistory(
                        team_id=team.id,
                        season=season,
                        league_id=team.league_id,
                        division_id=team.division_id,
                        wins=wins,
                        losses=losses,
                        final_standing=standing,
                        movement="stayed",
                    )
                )
        db.commit()

        process_season_end(2000, db)
        db.commit()
        # Rebuild so v2 payload overwrites any early freeze shape.
        write_yearly_report(db, 2000)
        db.commit()

        report = build_yearly_report(db, 2000)
        assert report is not None
        assert report["template_version"] == "SIM-532-v1"

        clubs = report["clubs"]
        assert clubs.get("sections"), "club history must be sectioned by league/subleague/division"
        section = clubs["sections"][0]
        assert section["league_name"]
        assert section["subleagues"]
        assert section["subleagues"][0]["divisions"]
        division = section["subleagues"][0]["divisions"][0]
        assert division.get("division_name")
        assert division.get("clubs")
        # Division colors preserved on section or club cells
        assert any(
            club.get("division_color") or division.get("division_color") for club in division["clubs"]
        )

        # SIM-410: accents are a family rooted at the league primary (not the global rainbow).
        league_row = db.get(League, section["league_id"])
        assert league_row is not None
        assert league_row.color_primary
        expected_accents = division_accent_colors(
            league_row.color_primary,
            league_row.color_secondary,
            2,  # East + West in the seeded league
        )
        assert len(expected_accents) == 2
        assert expected_accents[0] != expected_accents[1]
        seen_colors = {
            club.get("division_color") or division_block.get("division_color")
            for division_block in section["subleagues"][0]["divisions"]
            for club in division_block["clubs"]
        }
        seen_colors.discard(None)
        assert seen_colors
        assert seen_colors <= set(expected_accents)

        # Logo fields present on league chapters / club rows / cover (may be missing assets)
        assert "logo_path" in report["league_chapters"][0]
        assert "logo_paths" in report["league_chapters"][0]
        assert "logo_missing" in report["league_chapters"][0]
        assert "logo_path" in clubs["clubs"][0]
        assert "featured_logos" in report["cover"]

        # Standings / champion carry logo slots
        champ = report["league_chapters"][0].get("champion")
        if champ:
            assert "logo_path" in champ
            assert "logo_paths" in champ

        standings = report["league_chapters"][0].get("standings_snapshot") or []
        if standings:
            assert "logo_path" in standings[0]

        # Richer insight kinds / ranking movers
        kinds = {item.get("kind") for item in report.get("storylines") or []}
        assert kinds, "storylines should fire"
        richer = kinds & {"TITLE", "FORM", "DYNASTY", "COLLAPSE", "GROWER/SHRINKER", "STREAK", "BREAKOUT"}
        assert richer, f"expected expanded insight kinds, got {kinds}"

        movers = (report.get("rankings") or {}).get("growers_shrinkers") or report.get("ranking_movers") or []
        assert "growers" in (report.get("rankings") or {})
        assert "shrinkers" in (report.get("rankings") or {})

        # Madlibs contract intact
        for item in report.get("storylines") or []:
            assert item.get("kind")
            assert item.get("template")
            assert item.get("text")

        # CSV still works with hierarchical payload
        clubs_body = clubs_csv_text(report)
        assert "Club" in clubs_body
        assert "DivisionColor" in clubs_body
        nations_body = nations_csv_text(report)
        assert "Country" in nations_body
    finally:
        db.close()


def test_yearly_report_api_and_csv_endpoints() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _seed_league(db)
        process_season_end(2000, db)
        db.commit()
    finally:
        db.close()

    response = client.get("/api/yearly-report/season/2000")
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "yearly_report"
    assert body["template_version"] == "SIM-532-v1"
    assert body["cover"]["season"] == 2000
    assert "league_chapters" in body
    assert "storylines" in body
    assert "tournament_chapters" in body
    assert body["clubs"]["sections"]

    alias = client.get("/api/yearly-report/2000")
    assert alias.status_code == 200

    nations = client.get("/api/yearly-report/season/2000/csv/nations")
    assert nations.status_code == 200
    assert "text/csv" in nations.headers.get("content-type", "")
    assert "Country" in nations.text

    clubs = client.get("/api/yearly-report/2000/csv/clubs")
    assert clubs.status_code == 200
    assert "text/csv" in clubs.headers.get("content-type", "")
    assert "Club" in clubs.text


def test_yearly_report_404_when_empty() -> None:
    _wipe()
    response = client.get("/api/yearly-report/season/1999")
    assert response.status_code == 404


def _sim423_standings(*, with_names: bool) -> list[dict]:
    """Angels/Grays division winners; Aquasox + Seals wildcards (SIM-423 reported shape)."""
    rows = [
        {
            "id": 1,
            "name": "Los Angeles",
            "nick_name": "Angels",
            "abbreviation": "LAA",
            "wins": 57,
            "losses": 43,
            "final_standing": 1,
            "division_id": 10,
            "division_name": "East" if with_names else None,
        },
        {
            "id": 2,
            "name": "Seattle",
            "nick_name": "Aquasox",
            "abbreviation": "SEA",
            "wins": 54,
            "losses": 46,
            "final_standing": 2,
            "division_id": 10,
            "division_name": "East" if with_names else None,
        },
        {
            "id": 3,
            "name": "Washington",
            "nick_name": "Grays",
            "abbreviation": "WAS",
            "wins": 53,
            "losses": 47,
            "final_standing": 3,
            "division_id": 11,
            "division_name": "West" if with_names else None,
        },
        {
            "id": 4,
            "name": "San Francisco",
            "nick_name": "Seals",
            "abbreviation": "SFS",
            "wins": 52,
            "losses": 48,
            "final_standing": 4,
            "division_id": 11,
            "division_name": "West" if with_names else None,
        },
        {
            "id": 5,
            "name": "Portland",
            "nick_name": "Beavers",
            "abbreviation": "POR",
            "wins": 40,
            "losses": 60,
            "final_standing": 5,
            "division_id": 10,
            "division_name": "East" if with_names else None,
        },
    ]
    return rows


def test_sim423_division_leaders_and_wildcards_with_names() -> None:
    standings = _sim423_standings(with_names=True)
    leaders = _division_leaders(standings)
    leader_names = {item["team_name"] for item in leaders}
    assert leader_names == {"Los Angeles Angels", "Washington Grays"}
    assert {item["division"] for item in leaders} == {"East", "West"}
    assert all(item["division"] != "League" for item in leaders)

    wildcards = _wildcard_teams(standings, leaders, champion_team_id=1)
    wildcard_names = [item["team_name"] for item in wildcards]
    assert wildcard_names == ["Seattle Aquasox", "San Francisco Seals"]
    assert "Washington Grays" not in wildcard_names

    regular = _leaders_regular_season_text(leaders, wildcards)
    assert regular is not None
    assert "Los Angeles Angels" in regular
    assert "Washington Grays" in regular
    assert "led East" in regular
    assert "led West" in regular
    assert "Seattle Aquasox" in regular
    assert "San Francisco Seals" in regular
    assert regular.count("led") == 2


def test_sim423_division_id_fallback_without_names() -> None:
    """Option B: older almanac rows with division_id but no division_name still split correctly."""
    standings = _sim423_standings(with_names=False)
    leaders = _division_leaders(standings)
    assert len(leaders) == 2
    leader_names = {item["team_name"] for item in leaders}
    assert leader_names == {"Los Angeles Angels", "Washington Grays"}
    # Without DB, labels fall back to Division <id>, not a single collapsed "League".
    assert {item["division"] for item in leaders} == {"Division 10", "Division 11"}

    wildcards = _wildcard_teams(standings, leaders, champion_team_id=1)
    assert [item["team_name"] for item in wildcards] == [
        "Seattle Aquasox",
        "San Francisco Seals",
    ]


def test_sim423_yearly_report_rebuild_labels_two_divisions() -> None:
    """End-to-end: almanac standings carry division names; rebuild lists both leaders + true WCs."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        # Map seeded East/West clubs to the reported labeling case.
        # teams[0]=Alpha East, [1]=Beta East, [2]=Gamma West, [3]=Delta West
        records = [
            (teams[0], 57, 43, 1),  # East leader / champ stand-in
            (teams[1], 54, 46, 2),  # East wildcard
            (teams[2], 53, 47, 3),  # West leader (must NOT be wildcard)
            (teams[3], 52, 48, 4),  # West wildcard
        ]
        for team, wins, losses, standing in records:
            team.wins, team.losses = wins, losses
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2000,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=wins,
                    losses=losses,
                    final_standing=standing,
                    movement="stayed",
                )
            )
        db.commit()

        written = write_league_season_almanac(db, league_id=league.id, season=2000)
        assert written is not None
        almanac = db.scalar(
            select(LeagueSeasonAlmanac).where(
                LeagueSeasonAlmanac.league_id == league.id,
                LeagueSeasonAlmanac.season == 2000,
            )
        )
        assert almanac is not None
        standings = almanac.payload["standings"]
        assert all(row.get("division_name") for row in standings)

        # Simulate older frozen yearly report, then rebuild.
        db.add(YearlyReport(season=2000, payload={"kind": "yearly_report", "stale": True}))
        db.commit()
        write_yearly_report(db, 2000)
        db.commit()

        report = build_yearly_report(db, 2000)
        assert report is not None
        chapter = report["league_chapters"][0]
        leaders = chapter["division_leaders"]
        assert len(leaders) == 2
        assert {item["division"] for item in leaders} == {"East", "West"}
        leader_blob = " | ".join(item.get("team_name") or "" for item in leaders)
        assert teams[0].name in leader_blob  # East winner
        assert teams[2].name in leader_blob  # West winner
        wildcard_blob = " | ".join(item.get("team_name") or "" for item in chapter["wildcards"])
        assert teams[2].name not in wildcard_blob
        assert teams[1].name in wildcard_blob
        assert teams[3].name in wildcard_blob

        regular = chapter.get("regular_season") or ""
        madlib = chapter.get("madlib") or ""
        assert "led East" in regular and "led West" in regular
        assert "led East" in madlib and "led West" in madlib
        details = " | ".join(chapter.get("details") or [])
        assert "Division leaders:" in details
        assert "East" in details and "West" in details
        assert teams[2].name in details
        assert "Wildcards:" in details
        assert teams[2].name not in details.split("Wildcards:")[1]
    finally:
        db.close()


def _sim423_al2000_standings(*, with_names: bool) -> list[dict]:
    """AL 2000 UAT shape: Seals West #1, Rush West #2 (WC), Maroons East leader (not WC)."""
    return [
        {
            "id": 6,
            "name": "San Francisco",
            "nick_name": "Seals",
            "wins": 68,
            "losses": 32,
            "final_standing": 1,
            "division_id": 2,
            "division_name": "West" if with_names else None,
        },
        {
            "id": 8,
            "name": "Chicago",
            "nick_name": "Rush",
            "wins": 62,
            "losses": 38,
            "final_standing": 2,
            "division_id": 2,
            "division_name": "West" if with_names else None,
        },
        {
            "id": 3,
            "name": "Philadelphia",
            "nick_name": "Maroons",
            "wins": 59,
            "losses": 41,
            "final_standing": 3,
            "division_id": 1,
            "division_name": "East" if with_names else None,
        },
        {
            "id": 7,
            "name": "Miami",
            "nick_name": "Gators",
            "wins": 52,
            "losses": 48,
            "final_standing": 4,
            "division_id": 1,
            "division_name": "East" if with_names else None,
        },
    ]


def test_sim423_al2000_west_runner_up_is_wildcard_not_leader() -> None:
    """UAT: Rush is 2nd in West → wildcard; Maroons (East #1) must not be labeled WC."""
    standings = _sim423_al2000_standings(with_names=False)
    leaders = _division_leaders(standings)
    by_div = {item["division"]: item["team_name"] for item in leaders}
    assert by_div == {"Division 1": "Philadelphia Maroons", "Division 2": "San Francisco Seals"}
    assert "Chicago Rush" not in by_div.values()

    wildcards = _wildcard_teams(standings, leaders, champion_team_id=6)
    wildcard_names = [item["team_name"] for item in wildcards]
    assert wildcard_names == ["Chicago Rush", "Miami Gators"]
    assert "Philadelphia Maroons" not in wildcard_names

    named = _sim423_al2000_standings(with_names=True)
    named_leaders = _division_leaders(named)
    assert {item["division"]: item["team_name"] for item in named_leaders} == {
        "East": "Philadelphia Maroons",
        "West": "San Francisco Seals",
    }


def test_sim423_madlib_skips_self_defeat() -> None:
    """When RS champ lost the final, do not emit 'defeated <same team>'."""
    leaders = [
        {"division": "East", "team_name": "Philadelphia Maroons", "wins": 59, "losses": 41},
        {"division": "West", "team_name": "San Francisco Seals", "wins": 68, "losses": 32},
    ]
    wildcards = [{"team_name": "Chicago Rush"}, {"team_name": "Miami Gators"}]
    madlib = _league_chapter_madlib(
        champ_name="San Francisco Seals",
        opponent="San Francisco Seals",
        leaders=leaders,
        wildcards=wildcards,
        playoff_champion="Philadelphia Maroons",
    )
    assert "defeated San Francisco Seals" not in madlib
    assert "led East" in madlib and "led West" in madlib
    assert "Chicago Rush" in madlib


def test_sim423_get_yearly_report_auto_refreshes_collapsed_league() -> None:
    """Frozen 'League' collapse must refresh on GET when almanac has East/West division_ids."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        # Seals-West / Rush-West / Maroons-East / Gators-East standings shape.
        records = [
            (teams[2], 68, 32, 1),  # West leader (Gamma)
            (teams[3], 62, 38, 2),  # West #2 → WC (Delta) — must NOT be division leader
            (teams[0], 59, 41, 3),  # East leader (Alpha) — must NOT be wildcard
            (teams[1], 52, 48, 4),  # East #2 → WC (Beta)
        ]
        for team, wins, losses, standing in records:
            team.wins, team.losses = wins, losses
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2000,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=wins,
                    losses=losses,
                    final_standing=standing,
                    movement="stayed",
                )
            )
        db.flush()
        # Older almanac: division_id present, division_name missing (pre-Option A).
        east_id = teams[0].division_id
        west_id = teams[2].division_id
        stale_standings = [
            {
                "id": team.id,
                "name": team.name,
                "nick_name": team.nick_name,
                "wins": wins,
                "losses": losses,
                "final_standing": standing,
                "division_id": team.division_id,
                "division_name": None,
                "subleague_name": None,
            }
            for team, wins, losses, standing in records
        ]
        db.add(
            LeagueSeasonAlmanac(
                league_id=league.id,
                season=2000,
                payload={
                    "kind": "league_season",
                    "league_id": league.id,
                    "season": 2000,
                    "league_name": league.name,
                    "champion": stale_standings[0],
                    "standings": stale_standings,
                },
            )
        )
        # Stale yearly report matching UAT failure (single League bucket + West #2 as WC wrongly
        # only when leaders collapsed — East winner also mislabeled as WC).
        db.add(
            YearlyReport(
                season=2000,
                payload={
                    "kind": "yearly_report",
                    "season": 2000,
                    "league_chapters": [
                        {
                            "league_id": league.id,
                            "league_name": league.name,
                            "champion": {
                                "team_id": teams[2].id,
                                "team_name": f"{teams[2].name} {teams[2].nick_name}",
                                "wins": 68,
                                "losses": 32,
                            },
                            "division_leaders": [
                                {
                                    "division": "League",
                                    "team_id": teams[2].id,
                                    "team_name": f"{teams[2].name} {teams[2].nick_name}",
                                    "wins": 68,
                                    "losses": 32,
                                }
                            ],
                            "wildcards": [
                                {
                                    "team_name": f"{teams[3].name} {teams[3].nick_name}",
                                    "final_standing": 2,
                                },
                                {
                                    "team_name": f"{teams[0].name} {teams[0].nick_name}",
                                    "final_standing": 3,
                                },
                            ],
                            "madlib": (
                                f"Champion: {teams[2].name} {teams[2].nick_name} "
                                f"(defeated {teams[2].name} {teams[2].nick_name} in the final). "
                                f"Regular season: {teams[2].name} {teams[2].nick_name} (68-32) led League; "
                                f"wildcards: {teams[3].name} {teams[3].nick_name}, "
                                f"{teams[0].name} {teams[0].nick_name}."
                            ),
                            "details": [
                                f"Division leaders: {teams[2].name} {teams[2].nick_name} (68-32) — League",
                                f"Wildcards: {teams[3].name} {teams[3].nick_name}, "
                                f"{teams[0].name} {teams[0].nick_name}",
                            ],
                        }
                    ],
                },
            )
        )
        db.commit()

        report = get_yearly_report(db, 2000, backfill=True)
        assert report is not None
        chapter = report["league_chapters"][0]
        leaders = {item["division"]: item["team_name"] for item in chapter["division_leaders"]}
        assert leaders == {
            "East": f"{teams[0].name} {teams[0].nick_name}",
            "West": f"{teams[2].name} {teams[2].nick_name}",
        }
        wildcard_names = [item["team_name"] for item in chapter["wildcards"]]
        assert f"{teams[3].name} {teams[3].nick_name}" in wildcard_names  # West #2
        assert f"{teams[1].name} {teams[1].nick_name}" in wildcard_names  # East #2
        assert f"{teams[0].name} {teams[0].nick_name}" not in wildcard_names  # East winner
        assert "led East" in (chapter.get("madlib") or "")
        assert "led West" in (chapter.get("madlib") or "")
        assert "led League" not in (chapter.get("madlib") or "")
        assert f"(defeated {teams[2].name} {teams[2].nick_name} in the final)" not in (
            chapter.get("madlib") or ""
        )
        # Almanac rewrite should also attach division names.
        almanac = db.scalar(
            select(LeagueSeasonAlmanac).where(
                LeagueSeasonAlmanac.league_id == league.id,
                LeagueSeasonAlmanac.season == 2000,
            )
        )
        assert almanac is not None
        assert all(row.get("division_name") for row in almanac.payload["standings"])
        assert {east_id, west_id} == {
            row["division_id"] for row in almanac.payload["standings"] if row.get("division_id")
        }
    finally:
        db.close()


def test_sim423_chapter_champion_is_playoff_winner_not_rs_leader_and_stale_refreshes() -> None:
    """RS #1 lost the bracket: chapter champion/madlib must match the playoff champion.

    Live UAT shape: "Champion: Seals" while the podium listed #1 Maroons.
    """
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        # teams[2]=West RS #1 (lost final), teams[0]=East leader (playoff champion)
        records = [
            (teams[2], 68, 32, 1),
            (teams[3], 62, 38, 2),
            (teams[0], 59, 41, 3),
            (teams[1], 52, 48, 4),
        ]
        for team, wins, losses, standing in records:
            team.wins, team.losses = wins, losses
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2000,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=wins,
                    losses=losses,
                    final_standing=standing,
                    movement="stayed",
                )
            )
        db.commit()
        write_league_season_almanac(db, league_id=league.id, season=2000)

        playoff = Tournament(
            name="YRL Playoffs",
            abbreviation="YRLP",
            type="postseason_i",
            season=2000,
            league_id=league.id,
            status="complete",
        )
        db.add(playoff)
        db.flush()

        def _fin(team, place):
            return {"id": team.id, "name": team.name, "nick_name": team.nick_name, "place": place}

        db.add(
            TournamentAlmanac(
                tournament_id=playoff.id,
                payload={
                    "kind": "tournament",
                    "champion": {"id": teams[0].id, "name": teams[0].name, "nick_name": teams[0].nick_name},
                    "top_four": [_fin(teams[0], 1), _fin(teams[2], 2), _fin(teams[1], 3), _fin(teams[3], 3)],
                },
            )
        )
        db.commit()

        rs_leader = f"{teams[2].name} {teams[2].nick_name}"
        playoff_champ = f"{teams[0].name} {teams[0].nick_name}"

        report = build_yearly_report(db, 2000)
        chapter = report["league_chapters"][0]
        assert chapter["champion"]["team_name"] == playoff_champ
        assert chapter["champion"]["team_id"] == teams[0].id
        assert chapter["madlib"].startswith(f"Champion: {playoff_champ}")
        assert f"defeated {rs_leader} in the final" in chapter["madlib"]
        assert f"{rs_leader} (68-32) led West" in chapter["madlib"]
        assert report["cover"]["thesis"] and playoff_champ in report["cover"]["thesis"]

        # Frozen report with RS-leader-as-champion must be detected and rebuilt on GET.
        stale = dict(report)
        stale_chapter = dict(chapter)
        stale_chapter["champion"] = {**chapter["champion"], "team_id": teams[2].id, "team_name": rs_leader}
        stale["league_chapters"] = [stale_chapter]
        db.add(YearlyReport(season=2000, payload=stale))
        db.commit()
        refreshed = get_yearly_report(db, 2000, backfill=True)
        assert refreshed["league_chapters"][0]["champion"]["team_name"] == playoff_champ
    finally:
        db.close()


def test_sim423_history_year_window_clamps_to_epoch() -> None:
    """Empty 1993–1999 pads made club/national grids look like empty standings."""
    assert _history_year_window(2000) == [2000]
    assert _history_year_window(2003) == [2000, 2001, 2002, 2003]
    assert _history_year_window(2010) == list(range(2003, 2011))
    assert _yearly_report_has_pre_epoch_years(
        {"clubs": {"years": [1993, 1994, 2000]}, "nations": {"years": [2000]}}
    )
    assert not _yearly_report_has_pre_epoch_years(
        {"clubs": {"years": [2000, 2001]}, "nations": {"years": [2000]}}
    )


def test_sim423_get_yearly_report_auto_refreshes_pre_epoch_year_pads() -> None:
    """Frozen reports that still pad pre-epoch empty columns rebuild on GET."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        process_season_end(2000, db)
        db.commit()
        write_yearly_report(db, 2000)
        db.commit()

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2000))
        assert row is not None and isinstance(row.payload, dict)
        stale = dict(row.payload)
        clubs = dict(stale.get("clubs") or {})
        clubs["years"] = [1993, 1994, 1995, 1996, 1997, 1998, 1999, 2000]
        stale["clubs"] = clubs
        csv_block = dict(stale.get("csv") or {})
        csv_block["club_years"] = list(clubs["years"])
        stale["csv"] = csv_block
        row.payload = stale
        db.commit()

        report = get_yearly_report(db, 2000, backfill=True)
        assert report is not None
        assert report["clubs"]["years"] == [2000]
        assert report["nations"]["years"] == [2000]
        assert (report.get("csv") or {}).get("club_years") == [2000]
        # Prior SIM-423 leader math must still hold after the year-pad refresh.
        chapter = next(
            item for item in report["league_chapters"] if item.get("league_id") == league.id
        )
        leaders = {item["division"]: item["team_name"] for item in chapter["division_leaders"]}
        assert set(leaders) == {"East", "West"}
        assert chapter.get("standings_snapshot"), "league chapter standings must still render"
        assert len(chapter["standings_snapshot"]) >= 2
    finally:
        db.close()


def test_sim423_nation_codes_rebuild_when_prior_year_empty() -> None:
    """2002 report with filled 2002 codes must still rebuild when 2001 column is empty."""
    filled_current_empty_prior = {
        "nations": {
            "years": [2000, 2001, 2002],
            "csv_rows": [
                {
                    "nation_id": 1,
                    "year_codes": {"2000": "OLY-1", "2001": "", "2002": "EURO-3"},
                },
                {
                    "nation_id": 2,
                    "year_codes": {"2000": "ASIA", "2001": "", "2002": "ACN"},
                },
            ],
        }
    }
    assert _yearly_report_needs_nation_codes_rebuild(filled_current_empty_prior, 2002)

    all_years_filled = {
        "nations": {
            "years": [2000, 2001, 2002],
            "csv_rows": [
                {
                    "nation_id": 1,
                    "year_codes": {"2000": "OLY-1", "2001": "ASIA-S1", "2002": "EURO-3"},
                },
            ],
        }
    }
    assert not _yearly_report_needs_nation_codes_rebuild(all_years_filled, 2002)

    # Missing prior columns on the years list also forces a full-window rebuild.
    missing_window = {
        "nations": {
            "years": [2002],
            "csv_rows": [{"nation_id": 1, "year_codes": {"2002": "EURO-3"}}],
        }
    }
    assert _yearly_report_needs_nation_codes_rebuild(missing_window, 2002)


def test_sim423_get_yearly_report_backfills_prior_year_nation_codes(monkeypatch) -> None:
    """GET on season N rebuilds nations when a prior window year is frozen empty."""
    _wipe()
    db = SessionLocal()
    try:
        _seed_league(db)
        process_season_end(2000, db)
        db.commit()
        write_yearly_report(db, 2000)
        db.commit()

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2000))
        assert row is not None and isinstance(row.payload, dict)
        stale = dict(row.payload)
        # Pretend this is a 2002 report: current year has codes, prior year blank.
        nations = dict(stale.get("nations") or {})
        years = [2000, 2001, 2002]
        csv_rows = []
        for idx, raw in enumerate(nations.get("csv_rows") or [{"nation_id": 1, "country": "Pad"}]):
            out = dict(raw)
            out["year_codes"] = {
                "2000": "OLY-1" if idx == 0 else "",
                "2001": "",
                "2002": "EURO-2" if idx == 0 else "ASIA",
            }
            out["y_2000"] = out["year_codes"]["2000"]
            out["y_2001"] = ""
            out["y_2002"] = out["year_codes"]["2002"]
            csv_rows.append(out)
        nations["years"] = years
        nations["csv_rows"] = csv_rows
        nations["rows"] = csv_rows
        stale["nations"] = nations
        stale["season"] = 2002
        row.season = 2002
        row.payload = stale
        db.commit()

        rebuilt_rows = [
            {
                **csv_rows[0],
                "year_codes": {"2000": "OLY-1", "2001": "ASIA-17", "2002": "EURO-2"},
                "y_2001": "ASIA-17",
            }
        ]

        def _fake_nation_csv_and_summaries(_db, season):
            assert season == 2002
            return rebuilt_rows, [], years

        monkeypatch.setattr(
            "backend.yearly_report._nation_csv_and_summaries",
            _fake_nation_csv_and_summaries,
        )

        report = get_yearly_report(db, 2002, backfill=True)
        assert report is not None
        assert report["nations"]["years"] == years
        codes = (report["nations"]["csv_rows"][0].get("year_codes") or {})
        assert codes.get("2001") == "ASIA-17"
        assert codes.get("2002") == "EURO-2"
    finally:
        db.close()


def test_sim423_nation_panel_all_nations_no_briefs() -> None:
    """National summary shows all nations (not winners-only); no paragraph briefs; GET refreshes."""
    assert _season_code_has_result("OLY-1 BQ-72")
    assert not _season_code_has_result("BQ-70")

    rows = [
        {"nation_id": 1, "country": "Alpha", "year_codes": {"2000": "OLY-1"}},
        {"nation_id": 2, "country": "Bahamas", "year_codes": {"2000": ""}},
        {"nation_id": 3, "country": "Cambodia", "year_codes": {"2000": ""}},
        {"nation_id": 4, "country": "Delta", "year_codes": {"2000": "BQ-61"}},
    ]
    # Helper still classifies winners/BQ; UI uses full csv_rows (all nations).
    featured = _feature_nation_rows(rows, season=2000, bq_changed_ids={4})
    assert [row["country"] for row in featured] == ["Alpha", "Delta"]

    stale = {
        "kind": "yearly_report",
        "nations": {
            "summaries": [{"nation_id": 1, "paragraph": "Alpha played."}],
            "csv_rows": rows,
            "years": [2000],
        },
    }
    assert _yearly_report_needs_nation_panel_refresh(stale)

    _wipe()
    db = SessionLocal()
    try:
        _seed_league(db)
        process_season_end(2000, db)
        db.commit()
        write_yearly_report(db, 2000)
        db.commit()
        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2000))
        assert row is not None and isinstance(row.payload, dict)
        stale_payload = dict(row.payload)
        nations = dict(stale_payload.get("nations") or {})
        nations.pop("featured", None)
        nations["summaries"] = [{"nation_id": 1, "paragraph": "brief"}]
        csv_rows = list(nations.get("csv_rows") or [])
        while len(csv_rows) < 45:
            csv_rows.append(
                {
                    "nation_id": 9000 + len(csv_rows),
                    "country": f"Padland {len(csv_rows)}",
                    "year_codes": {"2000": ""},
                }
            )
        nations["csv_rows"] = csv_rows
        stale_payload["nations"] = nations
        row.payload = stale_payload
        db.commit()

        report = get_yearly_report(db, 2000, backfill=True)
        assert report is not None
        assert report["nations"].get("summaries") == []
        all_rows = report["nations"]["csv_rows"]
        assert len(all_rows) >= 45, "panel source must keep every nation (past Bahamas cutoff)"
        for item in all_rows:
            assert item.get("years"), "standings-colored year cells expected"
    finally:
        db.close()


def test_sim478_standings_snapshot_uses_record_order_and_consecutive_ranks() -> None:
    """Archived division-scoped standings cannot control order, inclusion, or rank."""
    standings = [
        # Division-scoped final_standing values deliberately disagree with record.
        {"id": 11, "name": "Also", "nick_name": "Ran", "wins": 40, "losses": 60, "final_standing": 1},
        {"id": 12, "name": "Best", "nick_name": "Club", "wins": 70, "losses": 30, "final_standing": 4},
        {"id": 13, "name": "Middle", "nick_name": "Club", "wins": 60, "losses": 40, "final_standing": 3},
        {"id": 14, "name": "Second", "nick_name": "Club", "wins": 65, "losses": 35, "final_standing": 2},
        {"id": 15, "name": "Fifth", "nick_name": "Club", "wins": 55, "losses": 45, "final_standing": 5},
        {"id": 16, "name": "Sixth", "nick_name": "Club", "wins": 50, "losses": 50, "final_standing": 6},
        # Strong record but archived final_standing=99 must still be included.
        {"id": 17, "name": "Late", "nick_name": "Add", "wins": 62, "losses": 38, "final_standing": 99},
        {"id": 18, "name": "Poor", "nick_name": "Club", "wins": 20, "losses": 80, "final_standing": 7},
        # Same wins/losses and win%: deterministic label/id fallback.
        {"id": 20, "name": "Zulu", "nick_name": "Club", "wins": 58, "losses": 42, "final_standing": 8},
        {"id": 19, "name": "Alpha", "nick_name": "Club", "wins": 58, "losses": 42, "final_standing": 9},
    ]

    rows = _standings_snapshot(standings, playoff_spots=4)
    by_name = {row["team_name"]: row for row in rows}

    assert [row["team_name"] for row in rows[:4]] == [
        "Best Club",
        "Second Club",
        "Late Add",
        "Middle Club",
    ]
    assert [row["final_standing"] for row in rows] == list(range(1, len(rows) + 1))
    assert by_name["Best Club"]["final_standing"] == 1
    assert by_name["Late Add"]["final_standing"] == 3, "archived 99 must not drop a qualifier"
    assert by_name["Middle Club"]["final_standing"] == 4
    assert by_name["Fifth Club"]["final_standing"] == 7
    # Below-cutoff, sub-.500 club is excluded rather than promoted by old rank.
    assert "Poor Club" not in by_name
    # Tied records use deterministic label ordering, independent of input order.
    assert [row["team_name"] for row in rows].index("Alpha Club") < [
        row["team_name"] for row in rows
    ].index("Zulu Club")
    assert all(row["final_standing"] == index for index, row in enumerate(rows, start=1))


def test_sim478_wildcards_fill_field_but_never_promote_or_label_champion() -> None:
    """Wildcard labels exclude a non-division-winning playoff champion."""
    standings = [
        {"id": 1, "name": "East", "nick_name": "Winner", "wins": 70, "losses": 30,
         "division_id": 10, "division_name": "East", "final_standing": 1},
        {"id": 2, "name": "West", "nick_name": "Winner", "wins": 68, "losses": 32,
         "division_id": 11, "division_name": "West", "final_standing": 1},
        # Best non-winner wins the playoff; must not be promoted/replaced by #5.
        {"id": 3, "name": "Playoff", "nick_name": "Champ", "wins": 66, "losses": 34,
         "division_id": 10, "division_name": "East", "final_standing": 8},
        {"id": 4, "name": "Other", "nick_name": "Wildcard", "wins": 60, "losses": 40,
         "division_id": 11, "division_name": "West", "final_standing": 7},
        {"id": 5, "name": "Outside", "nick_name": "Club", "wins": 59, "losses": 41,
         "division_id": 10, "division_name": "East", "final_standing": 2},
    ]
    leaders = _division_leaders(standings)
    assert {row["team_name"] for row in leaders} == {"East Winner", "West Winner"}

    wildcards = _wildcard_teams(
        standings,
        leaders,
        champion_team_id=3,
        wildcard_spots=2,
        playoff_field=4,
    )

    # Qualifiers are the two best non-leaders; champion is filtered only from labels.
    assert [row["team_name"] for row in wildcards] == ["Other Wildcard"]
    assert all(row["team_name"] != "Playoff Champ" for row in wildcards)
    assert all(row["team_name"] != "Outside Club" for row in wildcards), (
        "removing champion before slicing would wrongly promote the #5 club"
    )


def test_sim478_wildcard_entry_config_sets_spots_and_field() -> None:
    from backend.yearly_report import _entry_config_selection_counts

    entry_config = {
        "rules": [
            {"scope": "division", "selection": "top_n", "spots": 1},
            {"scope": "division", "selection": "top_n", "spots": 1},
            {"scope": "league", "selection": "wildcard", "spots": 2, "after": 2},
        ]
    }
    assert _entry_config_selection_counts(entry_config) == (2, 4)
    assert _entry_config_selection_counts({"rules": [{"scope": "league", "selection": "top_n", "spots": 4}]}) == (0, 4)
    assert _entry_config_selection_counts(None) is None


def test_sim478_tournament_podium_preserves_two_tied_third_places() -> None:
    """A four-team single-elim bracket has two semifinalists tied for 3rd."""
    _wipe()
    db = SessionLocal()
    try:
        _league, teams = _seed_league(db)
        champion, runner_up, semi_a, semi_b = teams
        tournament = Tournament(
            name="SIM-478 Cup",
            abbreviation="S478",
            type="international",
            team_source="club",
            season=2000,
            phase="intl_phase_i",
            status="complete",
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Bracket",
            format="single_elim",
            status="complete",
            config={"team_count": 4},
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate((champion, runner_up, semi_a, semi_b), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="champion" if team.id == champion.id else "eliminated",
                )
            )
        # Minimal almanac payload exercises podium preservation directly. The
        # live bracket backfill is covered by test_tournament_history.
        def _fin(team, place, *, tied=False):
            return {
                "id": team.id,
                "name": team.name,
                "nick_name": team.nick_name,
                "place": place,
                "tied": tied,
            }

        db.add(
            TournamentAlmanac(
                tournament_id=tournament.id,
                payload={
                    "kind": "tournament",
                    "champion": _fin(champion, 1),
                    "top_four": [
                        _fin(champion, 1),
                        _fin(runner_up, 2),
                        _fin(semi_a, 3, tied=True),
                        _fin(semi_b, 3, tied=True),
                    ],
                },
            )
        )
        db.commit()

        chapters = _tournament_chapters(db, 2000)
        chapter = next(row for row in chapters if row["tournament_id"] == tournament.id)
        podium = chapter["podium"]
        assert len(podium) == 4, "two T-3 semifinalists must not collapse into one row"
        assert [row["place"] for row in podium] == [1, 2, 3, 3]
        assert {row["team_id"] for row in podium[2:]} == {semi_a.id, semi_b.id}
        assert all(row["tied"] for row in podium[2:])
        assert chapter["champion"]["team_id"] == champion.id
        assert chapter["runner_up"]["team_id"] == runner_up.id
    finally:
        db.close()


def test_sim478_frozen_standings_stay_with_their_season_after_rollover() -> None:
    """Viewing 2000 after the world advances to 2001 must still show 2000 records."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        process_season_end(2000, db)
        db.commit()

        frozen = get_yearly_report(db, 2000, backfill=False)
        assert frozen is not None
        assert frozen["season"] == 2000
        assert frozen["cover"]["season"] == 2000
        chapter = next(row for row in frozen["league_chapters"] if row["league_id"] == league.id)
        before = {
            row["team_id"]: (row["wins"], row["losses"], row["final_standing"])
            for row in chapter["standings_snapshot"]
        }
        assert before
        assert [row["final_standing"] for row in chapter["standings_snapshot"]] == list(
            range(1, len(chapter["standings_snapshot"]) + 1)
        )

        # Simulate the season rollover writing different live records for 2001.
        for team in teams:
            team.wins, team.losses = 0, 0
        db.add(
            TeamSeasonHistory(
                team_id=teams[0].id,
                season=2001,
                league_id=league.id,
                division_id=teams[0].division_id,
                wins=1,
                losses=9,
                final_standing=4,
                movement="stayed",
            )
        )
        db.commit()

        after = get_yearly_report(db, 2000, backfill=True)
        assert after is not None
        assert after["season"] == 2000, "old report must not pick up the live season"
        assert after["cover"]["season"] == 2000
        assert after["paths"]["screen"] == "/yearly-report/2000"
        after_chapter = next(row for row in after["league_chapters"] if row["league_id"] == league.id)
        assert after_chapter["season"] == 2000
        assert {
            row["team_id"]: (row["wins"], row["losses"], row["final_standing"])
            for row in after_chapter["standings_snapshot"]
        } == before
        # A different season is a different archive, not a rewrite of 2000.
        assert get_yearly_report(db, 2001, backfill=False) is None
    finally:
        db.close()


def test_sim477_legacy_verbose_stage_codes_force_rebuild() -> None:
    """Frozen reports using old authored stage text must regenerate as TOKEN-S#.

    ``In progress`` keeps its spaced suffix and must not cause a rebuild loop.
    """
    legacy_verbose = {
        "nations": {
            "years": [2000],
            "csv_rows": [
                {"nation_id": 1, "year_codes": {"2000": "EURO - Group Stage BQ-50"}},
            ],
        }
    }
    assert _yearly_report_needs_nation_codes_rebuild(legacy_verbose, 2000)

    legacy_generic = {
        "nations": {
            "years": [2000],
            "csv_rows": [
                {"nation_id": 1, "year_codes": {"2000": "EURO - Stage 1 BQ-50"}},
            ],
        }
    }
    assert _yearly_report_needs_nation_codes_rebuild(legacy_generic, 2000)

    compact = {
        "nations": {
            "years": [2000],
            "csv_rows": [
                {"nation_id": 1, "year_codes": {"2000": "EURO-S1 BQ-50"}},
            ],
        }
    }
    assert not _yearly_report_needs_nation_codes_rebuild(compact, 2000)

    in_progress = {
        "nations": {
            "years": [2000],
            "csv_rows": [
                {"nation_id": 1, "year_codes": {"2000": "EURO-S1 ASIA - In progress"}},
            ],
        }
    }
    assert not _yearly_report_needs_nation_codes_rebuild(in_progress, 2000)


def _sim477_nation_codes_payload(code: object) -> dict:
    return {"nations": {"years": [2000], "csv_rows": [{"nation_id": 1, "year_codes": {"2000": code}}]}}


def test_sim477_bare_completed_nation_tokens_force_rebuild() -> None:
    """Frozen bare event tokens (often with BQ) must rebuild to place/stage form."""
    assert _yearly_report_needs_nation_codes_rebuild(
        _sim477_nation_codes_payload("EURO BQ-50"), 2000
    )
    assert _yearly_report_needs_nation_codes_rebuild(
        _sim477_nation_codes_payload("ASIA"), 2000
    )
    assert _yearly_report_needs_nation_codes_rebuild(
        _sim477_nation_codes_payload("EURO-S1 ASIA"), 2000
    )


def test_sim477_valid_nation_tokens_do_not_force_rebuild() -> None:
    """Valid stage/place/in-progress/BQ-only cells are stable across rebuild checks."""
    for code in (
        "EURO-S1",
        "EURO-1",
        "EURO - In progress",
        "EURO-S1 ASIA-3",
        "EURO-S1 ASIA - In progress",
        "BQ-50",
        "EURO-S1 BQ-50",
    ):
        assert not _yearly_report_needs_nation_codes_rebuild(
            _sim477_nation_codes_payload(code), 2000
        ), code


def test_sim477_get_yearly_report_replaces_frozen_bare_token(monkeypatch) -> None:
    """GET on a frozen report rebuilds a stale bare EURO token to stage form."""
    _wipe()
    db = SessionLocal()
    try:
        _seed_league(db)
        process_season_end(2000, db)
        db.commit()
        write_yearly_report(db, 2000)
        db.commit()

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2000))
        assert row is not None and isinstance(row.payload, dict)
        stale = dict(row.payload)
        nations = dict(stale.get("nations") or {})
        years = [2000]
        csv_rows = [{"nation_id": 1, "country": "Testland", "year_codes": {"2000": "EURO BQ-50"}}]
        nations["years"] = years
        nations["csv_rows"] = csv_rows
        nations["rows"] = csv_rows
        stale["nations"] = nations
        row.payload = stale
        db.commit()
        assert _yearly_report_needs_nation_codes_rebuild(stale, 2000)

        rebuilt_rows = [
            {
                "nation_id": 1,
                "country": "Testland",
                "year_codes": {"2000": "EURO-S1 BQ-50"},
                "y_2000": "EURO-S1 BQ-50",
            }
        ]

        def _fake_nation_csv_and_summaries(_db, season):
            assert season == 2000
            return rebuilt_rows, [], years

        monkeypatch.setattr(
            "backend.yearly_report._nation_csv_and_summaries",
            _fake_nation_csv_and_summaries,
        )

        report = get_yearly_report(db, 2000, backfill=True)
        assert report is not None
        assert report["nations"]["csv_rows"][0]["year_codes"]["2000"] == "EURO-S1 BQ-50"
        assert not _yearly_report_needs_nation_codes_rebuild(report, 2000)
    finally:
        db.close()


def test_sim477_nation_year_code_appends_deepest_stage_without_place() -> None:
    """Group-stage exits get a stage label, never an invented numeric place."""
    group_exit = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": None,
        "placement": "Eliminated — Group Stage",
        "stage_name": "Group Stage",
        "stage_number": 1,
    }
    assert _nation_year_code([group_exit]) == "EURO-S1"

    # Generic stage number wins over the authored stage name.
    numbered_stage = {
        **group_exit,
        "placement": "Eliminated — Stage 1",
        "stage_name": "Stage 1",
    }
    assert _nation_year_code([numbered_stage]) == "EURO-S1"

    # Missing stage_name can still use the structured stage number.
    no_name = {**group_exit, "placement": "Advanced", "stage_name": None}
    assert _nation_year_code([no_name]) == "EURO-S1"

    # Legacy placement text can recover a generic stage number without one.
    legacy = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": None,
        "placement": "Eliminated — Stage 3",
        "stage_name": "Some Authored Stage",
    }
    assert _nation_year_code([legacy]) == "EURO-S3"

    # Completed legacy rows without any stage metadata still cannot freeze bare.
    no_stage_metadata = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": None,
        "placement": "Eliminated",
        "stage_name": None,
        "stage_number": None,
    }
    assert _nation_year_code([no_stage_metadata]) == "EURO-S1"

    # In-progress appearances stay explicitly in progress.
    live = {
        **group_exit,
        "placement": "In progress",
        "stage_name": "Group Stage",
    }
    assert _nation_year_code([live]) == "EURO - In progress"

    assert tournament_result_stage_number(
        "Eliminated — Group Stage", stage_name="Group Stage", stage_number=1
    ) == 1
    assert tournament_result_stage_number(
        "Eliminated — Final Bracket · 5th",
        stage_name="Final Bracket",
        stage_number=2,
    ) == 2
    assert tournament_result_stage_number(
        "In progress", stage_name="Group Stage", stage_number=1
    ) is None
    assert tournament_result_stage_label(
        "Eliminated — Group Stage", stage_name="Group Stage", stage_number=1
    ) == "Stage 1"
    assert tournament_result_stage_label(
        "Eliminated — Final Bracket · 5th",
        stage_name="Final Bracket",
        stage_number=2,
    ) == "Stage 2"
    assert tournament_result_stage_label(
        "In progress", stage_name="Group Stage", stage_number=1
    ) is None


def test_sim477_nation_year_code_keeps_final_stage_place_compact() -> None:
    """Numeric final-stage places keep TOKEN-place; stage text is not appended."""
    champion = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": 1,
        "placement": "Champion",
        "stage_name": "Championship Bracket",
        "stage_number": 3,
    }
    tied_third = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": 3,
        "placement": "T-3",
        "stage_name": "Championship Bracket",
        "stage_number": 3,
    }
    deeper_place = {
        "tournament_name": "The Euro™",
        "abbreviation": "EURO",
        "rank": None,
        "placement": "Eliminated — Championship Bracket · 5th",
        "stage_name": "Championship Bracket",
        "stage_number": 3,
    }
    assert _nation_year_code([champion]) == "EURO-1"
    assert _nation_year_code([tied_third]) == "EURO-3"
    assert _nation_year_code([deeper_place]) == "EURO-5"

    olympic_exit = {
        "tournament_name": "Olympics",
        "abbreviation": "OLY",
        "rank": None,
        "placement": "Eliminated — Group Stage",
        "stage_name": "Group Stage",
        "stage_number": 1,
    }
    assert _nation_year_code([olympic_exit, champion]) == "OLY-S1 EURO-1"
    assert olympic_exit["rank"] is None, "stage fallback must not mutate/invent a place"


def test_sim477_nation_summary_year_cells_include_place_or_stage() -> None:
    """End-to-end: nation year_codes and packed year cells carry place or stage."""
    _wipe()
    db = SessionLocal()
    try:
        group_nation = Nation(name="Testland", abbreviation="TST", baseball_quality=50)
        champ_nation = Nation(name="Champland", abbreviation="CHP", baseball_quality=60)
        db.add_all([group_nation, champ_nation])
        db.flush()
        group_team = Team(
            name="Testland",
            nick_name="",
            abbreviation="TST",
            country="Testland",
            league_id=None,
        )
        champ_team = Team(
            name="Champland",
            nick_name="",
            abbreviation="CHP",
            country="Champland",
            league_id=None,
        )
        db.add_all([group_team, champ_team])
        db.flush()

        tournament = Tournament(
            name="The Euro™",
            abbreviation="EURO",
            type="international",
            team_source="national",
            season=2000,
            phase="intl_phase_i",
            status="complete",
        )
        db.add(tournament)
        db.flush()
        group_stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Group Stage",
            format="pool_play",
            status="complete",
            config={"team_count": 8},
        )
        final_stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name="Championship Bracket",
            format="double_elim",
            status="complete",
            config={"team_count": 2},
        )
        db.add_all([group_stage, final_stage])
        db.flush()
        db.add_all(
            [
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=group_stage.id,
                    team_id=group_team.id,
                    seed=8,
                    status="eliminated",
                ),
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=final_stage.id,
                    team_id=champ_team.id,
                    seed=1,
                    status="champion",
                ),
            ]
        )
        db.commit()

        rows, _summaries, years = _nation_csv_and_summaries(db, 2000)
        assert 2000 in years
        by_country = {row["country"]: row for row in rows}
        group_row = by_country["Testland"]
        champ_row = by_country["Champland"]

        # BQ may be appended to the current-year cell; the tournament code leads.
        assert group_row["year_codes"]["2000"].startswith("EURO-S1")
        assert group_row["years"][2000]["code"] == group_row["year_codes"]["2000"]
        assert not group_row["year_codes"]["2000"].startswith("EURO BQ")
        assert champ_row["year_codes"]["2000"].startswith("EURO-1")
        assert champ_row["years"]["2000"]["code"] == champ_row["year_codes"]["2000"]
    finally:
        db.close()


def _seed_late_debut_league(db, *, debut_season: int = 2002):
    """League whose first real archive season is ``debut_season`` (SIM-532 phantom column)."""
    league = create_league_from_payload(
        db,
        {
            "name": "Late Debut League",
            "abbreviation": "LDL",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 4},
            "subleagues": [{"name": "Main", "divisions": [{"name": "One"}]}],
            "teams": [
                {
                    "name": "Early",
                    "nick_name": "Eagles",
                    "abbreviation": "EEA",
                    "country": "Germany",
                    "city": "Berlin",
                    "subleague": "Main",
                    "division": "One",
                },
                {
                    "name": "Late",
                    "nick_name": "Lions",
                    "abbreviation": "LLI",
                    "country": "Germany",
                    "city": "Munich",
                    "subleague": "Main",
                    "division": "One",
                },
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all())
    for team in teams:
        team.debut_season = debut_season
    # Real first season at debut_season.
    for index, team in enumerate(teams):
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=debut_season,
                league_id=league.id,
                division_id=team.division_id,
                wins=3 - index,
                losses=index,
                final_standing=index + 1,
                movement="stayed",
            )
        )
    # Phantom pre-first-year column (Y−1) with standings → would emit D/W without the fix.
    phantom_year = debut_season - 1
    for index, team in enumerate(teams):
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=phantom_year,
                league_id=league.id,
                division_id=team.division_id,
                wins=0,
                losses=0,
                final_standing=index + 1,
                movement="stayed",
            )
        )
    db.add(
        LeagueSeasonAlmanac(
            league_id=league.id,
            season=debut_season,
            payload={"kind": "league", "season": debut_season},
        )
    )
    db.commit()
    return league, teams, phantom_year


def test_sim532_club_codes_blank_before_league_first_year() -> None:
    """League first archive season Y → column Y−1 stays empty; codes sit under Y."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams, phantom_year = _seed_late_debut_league(db, debut_season=2002)
        first_years = _league_first_years(db)
        assert first_years[league.id] == 2002

        rows, years, _colors = _club_year_codes(db, 2003)
        assert phantom_year in years
        assert 2002 in years
        by_abbr = {row["abbreviation"]: row for row in rows if row.get("league_id") == league.id}
        assert by_abbr
        for team in teams:
            row = by_abbr[team.abbreviation]
            assert row["years"][str(phantom_year)]["code"] == ""
            assert row.get(f"y_{phantom_year}") == ""
            # #1 from the real debut season lands under 2002, not the phantom column.
            if team.abbreviation == "EEA":
                assert "Δ" in row["years"]["2002"]["code"] or "δ" in row["years"]["2002"]["code"]
                assert "δ" not in row["years"][str(phantom_year)]["code"]
                assert "D" not in row["years"][str(phantom_year)]["code"]
    finally:
        db.close()


def test_sim532_repair_retargets_inaugural_off_by_one_stamp() -> None:
    """TeamSeasonHistory stamped at first_year−1 with no Y row moves onto the first year."""
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Stamp Fix League",
                "abbreviation": "SFL",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "One"}]}],
                "teams": [
                    {
                        "name": "Stamp",
                        "nick_name": "Sox",
                        "abbreviation": "SSX",
                        "country": "Germany",
                        "city": "Berlin",
                        "subleague": "Main",
                        "division": "One",
                    },
                    {
                        "name": "Other",
                        "nick_name": "Owls",
                        "abbreviation": "OOW",
                        "country": "Germany",
                        "city": "Hamburg",
                        "subleague": "Main",
                        "division": "One",
                    },
                ],
            },
        )
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        for team in teams:
            team.debut_season = 2002
        # Only a Y−1 stamp exists (classic inaugural off-by-one).
        for index, team in enumerate(teams):
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2001,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=2 - index,
                    losses=index,
                    final_standing=index + 1,
                    movement="stayed",
                )
            )
        db.commit()

        changed = _repair_inaugural_league_stamps(db)
        db.commit()
        assert changed >= 1
        seasons = {
            (row.team_id, row.season)
            for row in db.scalars(
                select(TeamSeasonHistory).where(TeamSeasonHistory.league_id == league.id)
            ).all()
        }
        for team in teams:
            assert (team.id, 2002) in seasons
            assert (team.id, 2001) not in seasons
    finally:
        db.close()


def test_sim532_get_yearly_report_clears_frozen_phantom_club_codes() -> None:
    """Frozen reports that baked Y−1 club codes rebuild/clear them on GET backfill."""
    _wipe()
    db = SessionLocal()
    try:
        league, teams, phantom_year = _seed_late_debut_league(db, debut_season=2002)
        write_yearly_report(db, 2003)
        db.commit()

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2003))
        assert row is not None and isinstance(row.payload, dict)
        stale = dict(row.payload)
        clubs = dict(stale.get("clubs") or {})
        csv_rows = list(clubs.get("csv_rows") or [])
        assert csv_rows
        poisoned = []
        for item in csv_rows:
            out = dict(item)
            years_map = dict(out.get("years") or {})
            years_map[str(phantom_year)] = {
                "code": "DW",
                "division_id": out.get("division_id"),
                "division_color": out.get("division_color"),
                "league_id": league.id,
            }
            out["years"] = years_map
            out[f"y_{phantom_year}"] = "DW"
            poisoned.append(out)
        clubs["csv_rows"] = poisoned
        clubs["clubs"] = poisoned
        stale["clubs"] = clubs
        csv_block = dict(stale.get("csv") or {})
        csv_block["clubs"] = poisoned
        stale["csv"] = csv_block
        row.payload = stale
        db.commit()

        assert _yearly_report_needs_club_codes_rebuild(db, stale, 2003)

        report = get_yearly_report(db, 2003, backfill=True)
        assert report is not None
        refreshed_rows = (report.get("clubs") or {}).get("csv_rows") or []
        league_rows = [item for item in refreshed_rows if item.get("league_id") == league.id]
        assert league_rows
        for item in league_rows:
            assert (item.get("years") or {}).get(str(phantom_year), {}).get("code") == ""
            assert item.get(f"y_{phantom_year}") == ""
            if item.get("abbreviation") == teams[0].abbreviation:
                code_2002 = (item.get("years") or {}).get("2002", {}).get("code") or ""
                assert code_2002  # real debut-season codes remain under 2002
    finally:
        db.close()


def _seed_club_history(db, league, teams, season: int) -> None:
    for index, team in enumerate(teams):
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=season,
                league_id=league.id,
                division_id=team.division_id,
                wins=4 - index,
                losses=index,
                final_standing=index + 1,
                movement="stayed",
            )
        )
    db.commit()


def _add_finished_tournament(
    db,
    *,
    name: str,
    abbreviation: str,
    type_: str,
    season: int,
    champion,
    others: list,
    team_source: str = "club",
    league_id: int | None = None,
) -> Tournament:
    tournament = Tournament(
        name=name,
        abbreviation=abbreviation,
        type=type_,
        team_source=team_source,
        season=season,
        league_id=league_id,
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
        config={"team_count": 1 + len(others)},
    )
    db.add(stage)
    db.flush()
    field = [champion, *others]
    for seed, team in enumerate(field, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="champion" if team.id == champion.id else "eliminated",
            )
        )
    db.commit()
    return tournament


def _club_code(rows: list[dict], abbreviation: str, year: int) -> str:
    row = next(item for item in rows if item.get("abbreviation") == abbreviation)
    return (row.get("years") or {}).get(str(year), {}).get("code") or ""


def test_sim543_club_code_legend_and_stack() -> None:
    assert list(_CLUB_CODE_LEGEND.items()) == [
        ("Θ", "Cup winner"),
        ("δ", "Division winner"),
        ("Δ", "Table winner"),
        ("Ψ", "League playoff appearance"),
        ("Φ", "League bracket winner"),
        ("γ", "GAC appearance"),
        ("Γ", "GAC winner"),
        ("Ξ", "Worldwide Fight champ"),
    ]
    assert "W" not in _CLUB_CODE_LEGEND
    assert "D" not in _CLUB_CODE_LEGEND
    _wipe()
    db = SessionLocal()
    try:
        league, teams = _seed_league(db)
        _seed_club_history(db, league, teams, 2000)
        champ, runner, west, fourth = teams
        _add_finished_tournament(
            db,
            name="YRL Playoffs",
            abbreviation="YRLP",
            type_="postseason_i",
            season=2000,
            champion=champ,
            others=[runner, west],
            league_id=league.id,
        )
        _add_finished_tournament(
            db,
            name="Global Assembly of Champions",
            abbreviation="GAC",
            type_="gac",
            season=2000,
            champion=west,
            others=[champ, runner],
        )
        _add_finished_tournament(
            db,
            name="WorldWide Fight",
            abbreviation="WWF",
            type_="international",
            season=2000,
            champion=fourth,
            others=[west],
            team_source="national",
        )
        _add_finished_tournament(
            db,
            name="Super Test Early Cup",
            abbreviation="STEC",
            type_="league_cup",
            season=2000,
            champion=runner,
            others=[champ, fourth],
        )
        _add_finished_tournament(
            db,
            name="Super Test Late Cup",
            abbreviation="STLC",
            type_="league_cup",
            season=2000,
            champion=runner,
            others=[west],
        )
        _add_finished_tournament(
            db,
            name="World Cup",
            abbreviation="WC",
            type_="international",
            season=2000,
            champion=champ,
            others=[fourth],
            team_source="national",
        )

        rows, _years, _colors = _club_year_codes(db, 2000)
        champ_code = _club_code(rows, champ.abbreviation, 2000)
        runner_code = _club_code(rows, runner.abbreviation, 2000)
        west_code = _club_code(rows, west.abbreviation, 2000)
        fourth_code = _club_code(rows, fourth.abbreviation, 2000)

        assert champ_code.startswith("δΔ")
        assert "W" not in champ_code
        assert "ΨΦ" in champ_code
        assert "γ" in champ_code
        assert "Γ" not in champ_code
        assert "Θ" not in champ_code
        assert "Ξ" not in champ_code
        assert champ_code == "δΔΨΦγ"

        assert runner_code.startswith("ΘΘ")
        assert "Ψ" in runner_code
        assert "Φ" not in runner_code
        assert "Ξ" not in runner_code
        assert "γ" in runner_code
        assert "C" not in runner_code

        assert "γΓ" in west_code
        assert "Θ" not in west_code
        assert "Ξ" not in west_code

        assert "Ξ" in fourth_code
        assert "Θ" not in fourth_code
        assert "F" not in fourth_code

        report = build_yearly_report(db, 2000)
        legend = (report.get("clubs") or {}).get("legend") or {}
        assert list(legend.items()) == list(_CLUB_CODE_LEGEND.items())
        csv_body = clubs_csv_text(report)
        assert champ_code in csv_body
        assert "ΨΦ" in csv_body
        assert "γΓ" in csv_body
        assert "ΘΘ" in csv_body
        grid_rows = (report.get("clubs") or {}).get("clubs") or []
        grid_champ = next(item for item in grid_rows if item.get("abbreviation") == champ.abbreviation)
        grid_code = ((grid_champ.get("years") or {}).get("2000") or {}).get("code")
        assert grid_code == champ_code
        assert "Ψ" in grid_code and "Φ" in grid_code
        assert "δ" in grid_code and "Δ" in grid_code
        assert "δ" != "Δ"
        assert "γ" != "Γ"
    finally:
        db.close()


def test_sim543_get_rebuilds_frozen_old_legend_and_keeps_pre_debut_blanks() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league, teams, phantom_year = _seed_late_debut_league(db, debut_season=2002)
        write_yearly_report(db, 2003)
        db.commit()

        row = db.scalar(select(YearlyReport).where(YearlyReport.season == 2003))
        assert row is not None and isinstance(row.payload, dict)
        stale = dict(row.payload)
        clubs = dict(stale.get("clubs") or {})
        clubs["legend"] = {
            "D": "Division winner",
            "W": "League table #1",
            "P": "Playoff appearance",
            "F": "Finalist",
            "G": "GAC appearance",
            "C": "GAC champion",
        }
        csv_rows = list(clubs.get("csv_rows") or [])
        poisoned = []
        for item in csv_rows:
            out = dict(item)
            years_map = dict(out.get("years") or {})
            years_map["2002"] = {
                **(years_map.get("2002") or {}),
                "code": "DWPF",
            }
            years_map[str(phantom_year)] = {
                "code": "",
                "division_id": None,
                "division_color": None,
                "league_id": league.id,
            }
            out["years"] = years_map
            out["y_2002"] = "DWPF"
            out[f"y_{phantom_year}"] = ""
            poisoned.append(out)
        clubs["csv_rows"] = poisoned
        clubs["clubs"] = poisoned
        stale["clubs"] = clubs
        csv_block = dict(stale.get("csv") or {})
        csv_block["clubs"] = poisoned
        stale["csv"] = csv_block
        row.payload = stale
        db.commit()

        assert _yearly_report_needs_club_codes_rebuild(db, stale, 2003)
        report = get_yearly_report(db, 2003, backfill=True)
        assert report is not None
        legend = (report.get("clubs") or {}).get("legend") or {}
        assert list(legend.items()) == list(_CLUB_CODE_LEGEND.items())
        refreshed_rows = (report.get("clubs") or {}).get("csv_rows") or []
        league_rows = [item for item in refreshed_rows if item.get("league_id") == league.id]
        assert league_rows
        for item in league_rows:
            assert (item.get("years") or {}).get(str(phantom_year), {}).get("code") == ""
            code_2002 = (item.get("years") or {}).get("2002", {}).get("code") or ""
            assert "W" not in code_2002
            if item.get("abbreviation") == teams[0].abbreviation:
                assert "Δ" in code_2002 or "δ" in code_2002
        csv_body = clubs_csv_text(report)
        rebuilt_codes = "".join(
            (item.get("years") or {}).get("2002", {}).get("code") or "" for item in league_rows
        )
        assert "W" not in rebuilt_codes
        assert "D" not in rebuilt_codes
        assert "T" not in rebuilt_codes
        assert "δΔ" in csv_body or "Δ" in csv_body
    finally:
        db.close()


def test_sim545_get_does_not_rebuild_just_written_report(monkeypatch) -> None:
    _wipe()
    db = SessionLocal()
    try:
        _seed_league(db)
        process_season_end(2000, db)
        written = write_yearly_report(db, 2000)
        db.commit()
        assert written is not None
        assert written.payload.get("sim545_complete") is True

        def _no_rebuild(*_args, **_kwargs):
            raise AssertionError("GET rebuilt a just-written yearly report")

        monkeypatch.setattr("backend.yearly_report.write_yearly_report", _no_rebuild)
        monkeypatch.setattr("backend.yearly_report._club_year_codes", _no_rebuild)
        report = get_yearly_report(db, 2000, backfill=True)
        assert report is not None
        assert report["kind"] == "yearly_report"
        assert report.get("sim545_complete") is True
    finally:
        db.close()
