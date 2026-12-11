"""FILE GUIDE
This file checks logos and player nationality. Nations should map to the right
regions, names should weight toward larger countries, logo files should resolve
correctly (including tricky cases like Åland vs New Zealand), and the missing-
logos API should skip playoff tournaments.
"""

from __future__ import annotations

import random
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from sqlalchemy import select

from backend.database import SessionLocal
from backend.enums import LeagueRegion
from backend.logo_utils import (
    clear_logo_caches,
    logo_fully_missing,
    logo_palette,
    parse_logo_filename,
    resolve_logo_variants,
)
from backend.main import app
from backend.models import Tournament
from backend.names_parser import OOTPNameGenerator
from backend.region_data import nation_source_ids_for_league_region
from backend.seed import seed_database


@pytest.fixture
def client():
    return TestClient(app)


# ---------------------------------------------------------------------------
# Nation regions and random name generation
# ---------------------------------------------------------------------------

def test_nation_source_ids_for_pacific_region():
    """The Pacific league region should include many nations, including Australia."""
    ids = nation_source_ids_for_league_region(LeagueRegion.PACIFIC)
    assert len(ids) >= 10
    # Plain: Australia (source id 12) should be in the Pacific pool
    assert 12 in ids  # Australia in region_nations.csv


def test_choose_nation_for_league_region_is_population_weighted():
    """When picking random nationalities, larger countries like the USA should appear more often."""
    generator = OOTPNameGenerator()
    generator.ensure_loaded()
    rng = random.Random(42)
    picks = Counter()
    for _ in range(500):
        nation = generator.choose_nation_for_league_region(LeagueRegion.ANGLO_AMERICA, rng=rng)
        picks[nation.name] += 1
    # Plain: USA should dominate smaller Anglo America nations in the sample
    assert picks["USA"] > picks.get("Canada", 0)
    assert picks["USA"] > picks.get("Greenland", 0)


def test_generate_name_for_nation_returns_profile():
    """Generated player names should belong to the requested nation and include a space."""
    generator = OOTPNameGenerator()
    generator.ensure_loaded()
    profile = generator.get_nation("Canada")
    assert profile is not None
    name, nation = generator.generate_name_for_nation(profile, rng=random.Random(1))
    assert " " in name
    assert nation.name == "Canada"


# ---------------------------------------------------------------------------
# Logo file resolution
# ---------------------------------------------------------------------------

def test_nations_logo_folder_resolves_variants(tmp_path, monkeypatch):
    """Nation logo files on disk should resolve to the correct main image path."""
    from backend.config import get_settings

    nations_dir = tmp_path / "logos" / "nations"
    nations_dir.mkdir(parents=True)
    (nations_dir / "Canada_CAN_b90b2e_ffffff.png").write_bytes(b"png")
    (nations_dir / "American_Samoa_ASA_000066_bd1021.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    variants = resolve_logo_variants("nations", "Canada", "CAN")
    assert "main" in variants
    assert variants["main"].endswith("Canada_CAN_b90b2e_ffffff.png")
    assert logo_fully_missing("nations", "Canada", "CAN") is False
    assert logo_fully_missing("nations", "Mexico", "MEX") is True

    samoa = resolve_logo_variants("nations", "American Samoa", "ASA")
    assert "main" in samoa
    assert samoa["main"].endswith("American_Samoa_ASA_000066_bd1021.png")
    assert logo_fully_missing("nations", "American Samoa", "ASA") is False

    clear_logo_caches()


def test_alt_and_throwback_variants_resolve(tmp_path, monkeypatch):
    """_alt / _throwback files classify as their own variants, not as main."""
    from backend.config import get_settings
    from backend.logo_utils import _detect_variant

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)
    (teams_dir / "sydney_blue_sox_0e2443_5cb1e3.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_alt.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_throwback.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    assert _detect_variant("sydney_blue_sox_alt") == "alt"
    assert _detect_variant("sydney_blue_sox_secondary") == "alt"
    assert _detect_variant("sydney_blue_sox_throwback") == "throwback"
    assert _detect_variant("sydney_blue_sox_tb") == "throwback"

    variants = resolve_logo_variants("teams", "Sydney", "Blue Sox")
    assert variants["main"].endswith("sydney_blue_sox_0e2443_5cb1e3.png")
    assert variants["alt"].endswith("sydney_blue_sox_alt.png")
    assert variants["throwback"].endswith("sydney_blue_sox_throwback.png")

    clear_logo_caches()


def test_home_and_away_tags_resolve(tmp_path, monkeypatch):
    """_home / _away suffix a type or stand alone as venue marks."""
    from backend.config import get_settings
    from backend.logo_utils import _detect_variant

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)
    (teams_dir / "sydney_blue_sox_0e2443_5cb1e3.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_wordmark.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_wordmark_away.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_wordmark_home.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_home.png").write_bytes(b"png")
    (teams_dir / "sydney_blue_sox_away.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    assert _detect_variant("sydney_blue_sox_wordmark_away") == "wordmark_away"
    assert _detect_variant("sydney_blue_sox_wordmark_home") == "wordmark_home"
    assert _detect_variant("sydney_blue_sox_home") == "home"
    assert _detect_variant("sydney_blue_sox_away") == "away"
    assert _detect_variant("sydney_blue_sox_alt_away") == "alt_away"

    variants = resolve_logo_variants("teams", "Sydney", "Blue Sox")
    assert variants["main"].endswith("sydney_blue_sox_0e2443_5cb1e3.png")
    assert variants["wordmark"].endswith("sydney_blue_sox_wordmark.png")
    assert variants["wordmark_away"].endswith("sydney_blue_sox_wordmark_away.png")
    assert variants["wordmark_home"].endswith("sydney_blue_sox_wordmark_home.png")
    assert variants["home"].endswith("sydney_blue_sox_home.png")
    assert variants["away"].endswith("sydney_blue_sox_away.png")

    clear_logo_caches()


def test_aland_logo_does_not_match_new_zealand(tmp_path, monkeypatch):
    """Åland's logo lookup should not accidentally pick New Zealand files."""
    from backend.config import get_settings

    nations_dir = tmp_path / "logos" / "nations"
    nations_dir.mkdir(parents=True)
    (nations_dir / "New_Zealand_NZ_003366_ffffff.png").write_bytes(b"png")
    (nations_dir / "New_Zealand_NZ_insig.png").write_bytes(b"png")
    (nations_dir / "Aland_ALD_0055aa_ffffff.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    aland = resolve_logo_variants("nations", "Åland", "ALD")
    assert aland["main"].endswith("Aland_ALD_0055aa_ffffff.png")
    assert all("Zealand" not in path for path in aland.values())

    new_zealand = resolve_logo_variants("nations", "New Zealand", "NZL")
    assert new_zealand["main"].endswith("New_Zealand_NZ_003366_ffffff.png")

    clear_logo_caches()


def test_logo_palette_is_first_to_last_unique():
    """Brand colours come from the first unique hex groups, not the last."""
    primary, secondary = parse_logo_filename(
        "Olympics_OLY_0081c8_fcb131_00a651_ee334e_000000.png"
    )
    assert primary == "#0081C8"
    assert secondary == "#FCB131"
    assert logo_palette("Olympics_OLY_0081c8_fcb131_00a651_ee334e_000000.png") == [
        "#0081C8",
        "#FCB131",
        "#00A651",
        "#EE334E",
    ]
    # Duplicates are skipped so a dumped palette still yields four distinct colours.
    assert logo_palette(
        "annapurna_mr_419C22_000000_FECE2E_419C22_000000_FFFFFF_419C22_419C22.png"
    ) == ["#419C22", "#000000", "#FECE2E", "#FFFFFF"]


def test_reported_missing_logo_entities_resolve(tmp_path, monkeypatch):
    """Previously reported missing logos should now resolve when the files exist."""
    from backend.config import get_settings

    nations_dir = tmp_path / "logos" / "nations"
    leagues_dir = tmp_path / "logos" / "leagues"
    nations_dir.mkdir(parents=True)
    leagues_dir.mkdir(parents=True)

    nation_files = {
        "central_africa_republic_CAR_003082_289728_ffce00_d21034.png",
        "dr_congo_CGO_00904b_ffef00_de0000.png",
        "congo_CGO_103063_EE9E30.png",
        "st_helena_STHL_FC5000_000000.png",
        "st_lucia_SLU_FFD100_0077cb_000000_ffffff.png",
    }
    for filename in nation_files:
        (nations_dir / filename).write_bytes(b"png")

    (leagues_dir / "Asia_League_ASIA_162856_EA1833.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    assert logo_fully_missing("leagues", "The Asia League", "TAL") is False
    assert logo_fully_missing("nations", "Central African Republic", "CTA") is False
    assert logo_fully_missing("nations", "DR Congo", "COD") is False
    assert logo_fully_missing("nations", "St. Helena", "STH") is False
    assert logo_fully_missing("nations", "St. Lucia", "LCA") is False

    dr_congo = resolve_logo_variants("nations", "DR Congo", "COD")
    assert dr_congo["main"].endswith("dr_congo_CGO_00904b_ffef00_de0000.png")

    congo = resolve_logo_variants("nations", "Congo", "CGO")
    assert congo["main"].endswith("congo_CGO_103063_EE9E30.png")

    clear_logo_caches()


def test_logo_dir_cache_invalidates_when_png_added(tmp_path, monkeypatch):
    """Cached miss should resolve after a matching PNG is dropped without restart."""
    from backend.config import get_settings

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    assert resolve_logo_variants("teams", "Tokyo", "Shoguns") == {}
    assert logo_fully_missing("teams", "Tokyo", "Shoguns") is True

    (teams_dir / "tokyo_shoguns_0a1b2c_d4e5f6.png").write_bytes(b"png")

    variants = resolve_logo_variants("teams", "Tokyo", "Shoguns")
    assert "main" in variants
    assert variants["main"].endswith("tokyo_shoguns_0a1b2c_d4e5f6.png")
    assert logo_fully_missing("teams", "Tokyo", "Shoguns") is False

    clear_logo_caches()


def test_la_paz_keeps_short_place_particle_tokens(tmp_path, monkeypatch):
    """Title-case particles like La/El must stay in name tokens so la_paz_* files match."""
    from backend.config import get_settings

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)
    (teams_dir / "la_paz_palomas_ffffff_000000.png").write_bytes(b"png")
    (teams_dir / "la_paz_palomas_small.png").write_bytes(b"png")
    (teams_dir / "la_paz_condores_002f87_d11f2d_FFE351.png").write_bytes(b"png")
    (teams_dir / "la_paz_condores_small.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    palomas = resolve_logo_variants("teams", "La Paz", "Palomas")
    assert palomas["main"].endswith("la_paz_palomas_ffffff_000000.png")
    assert palomas["small"].endswith("la_paz_palomas_small.png")

    condores = resolve_logo_variants("teams", "La Paz", "Cóndores")
    assert condores["main"].endswith("la_paz_condores_002f87_d11f2d_FFE351.png")
    assert logo_fully_missing("teams", "La Paz", "Palomas") is False

    clear_logo_caches()


def test_boston_bruins_logos_resolve_with_whitespace_hygiene(tmp_path, monkeypatch):
    """Boston Bruins assets must resolve; spaced stems / padded names must not false-miss."""
    from backend.config import get_settings

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)
    (teams_dir / "boston_bruins_000000_FFB81C.png").write_bytes(b"png")
    (teams_dir / "boston_bruins_small.png").write_bytes(b"png")
    (teams_dir / "boston_bruins_insig.png").write_bytes(b"png")
    # Historical defect: literal space before .png must still match as main.
    (teams_dir / "hartford_whalers_112233_445566 .png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    variants = resolve_logo_variants("teams", "Boston", "Bruins")
    assert "main" in variants
    assert "small" in variants
    assert "insig" in variants
    assert variants["main"].endswith("boston_bruins_000000_FFB81C.png")
    assert logo_fully_missing("teams", "Boston", "Bruins") is False
    assert logo_fully_missing("teams", "Boston ", " Bruins") is False

    whalers = resolve_logo_variants("teams", "Hartford", "Whalers")
    assert "main" in whalers
    assert whalers["main"].endswith("hartford_whalers_112233_445566 .png")
    assert logo_fully_missing("teams", "Hartford", "Whalers") is False

    clear_logo_caches()


def test_logo_dir_cache_invalidates_for_nations_leagues_tournaments(tmp_path, monkeypatch):
    """Same mtime/count invalidation applies across all logo folders."""
    from backend.config import get_settings

    for folder in ("nations", "leagues", "tournaments"):
        (tmp_path / "logos" / folder).mkdir(parents=True)

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    assert resolve_logo_variants("nations", "Canada", "CAN") == {}
    assert resolve_logo_variants("leagues", "Pacific Baseball League", "PBL") == {}
    assert resolve_logo_variants("tournaments", "World Baseball Classic", "WBC") == {}

    (tmp_path / "logos" / "nations" / "Canada_CAN_b90b2e_ffffff.png").write_bytes(b"png")
    (tmp_path / "logos" / "leagues" / "Pacific_Baseball_League_PBL_D70916_000000.png").write_bytes(b"png")
    (tmp_path / "logos" / "tournaments" / "World_Baseball_Classic_WBC_003366_ffffff.png").write_bytes(b"png")

    assert "main" in resolve_logo_variants("nations", "Canada", "CAN")
    assert "main" in resolve_logo_variants("leagues", "Pacific Baseball League", "PBL")
    assert "main" in resolve_logo_variants("tournaments", "World Baseball Classic", "WBC")

    clear_logo_caches()


def test_empty_logo_path_heals_on_team_payload(tmp_path, monkeypatch):
    """Empty stored logo_path should be filled when a matching file appears on disk."""
    from backend.config import get_settings
    from backend.database import SessionLocal
    from backend.models import Team
    from backend.serializers import team_payload

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    db = SessionLocal()
    try:
        team = Team(
            name="Tokyo",
            nick_name="Shoguns",
            abbreviation="TOK",
            country="Japan",
            logo_path=None,
            color_primary="#111111",
            color_secondary="#222222",
            wins=0,
            losses=0,
        )
        db.add(team)
        db.flush()

        payload_miss = team_payload(team)
        assert payload_miss["logo_missing"] is True
        assert team.logo_path is None

        (teams_dir / "tokyo_shoguns_0a1b2c_d4e5f6.png").write_bytes(b"png")

        payload_hit = team_payload(team)
        assert payload_hit["logo_missing"] is False
        assert payload_hit["logo_path"].endswith("tokyo_shoguns_0a1b2c_d4e5f6.png")
        assert team.logo_path is not None
        assert team.logo_path.endswith("tokyo_shoguns_0a1b2c_d4e5f6.png")
        assert db.info.get("pending_logo_heals") is True
    finally:
        db.rollback()
        db.close()
        clear_logo_caches()


# ---------------------------------------------------------------------------
# Missing logos API
# ---------------------------------------------------------------------------

def test_missing_logos_api(client):
    """The missing-logos endpoint should return a count and a list of items."""
    response = client.get("/api/logos/missing")
    assert response.status_code == 200
    payload = response.json()
    assert "count" in payload
    assert "items" in payload
    assert isinstance(payload["items"], list)


def test_missing_logos_api_excludes_boston_bruins_when_files_exist(tmp_path, monkeypatch, client):
    """Club with on-disk Bruins assets must not appear in /api/logos/missing."""
    from backend.config import get_settings
    from backend.database import SessionLocal
    from backend.models import Team

    teams_dir = tmp_path / "logos" / "teams"
    teams_dir.mkdir(parents=True)
    (teams_dir / "boston_bruins_000000_FFB81C.png").write_bytes(b"png")
    (teams_dir / "boston_bruins_small.png").write_bytes(b"png")
    (teams_dir / "boston_bruins_insig.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    db = SessionLocal()
    team_id = None
    try:
        team = Team(
            name="Boston",
            nick_name="Bruins",
            abbreviation="BOS",
            country="USA",
            logo_path=None,
            color_primary="#000000",
            color_secondary="#FFB81C",
            wins=0,
            losses=0,
        )
        db.add(team)
        db.commit()
        team_id = team.id

        response = client.get("/api/logos/missing")
        assert response.status_code == 200
        payload = response.json()
        bruins_items = [
            item
            for item in payload["items"]
            if item.get("entity_type") == "team"
            and "Bruins" in item.get("name", "")
            and item.get("entity_id") == team_id
        ]
        assert bruins_items == []
        # Banner copy depends on folder-specific expected_path for club teams.
        team_items = [item for item in payload["items"] if item.get("folder") == "teams"]
        assert all(item.get("expected_path") == "static/logos/teams/" for item in team_items)
    finally:
        if team_id is not None:
            leftover = db.get(Team, team_id)
            if leftover is not None:
                db.delete(leftover)
                db.commit()
        db.close()
        clear_logo_caches()


def test_missing_logos_excludes_playoff_tournaments(client):
    """Playoff tournaments should not appear in the missing-logos report."""
    seed_database()
    db = SessionLocal()
    try:
        playoff_ids = {
            tournament.id
            for tournament in db.scalars(
                select(Tournament).where(Tournament.type.in_(("postseason", "postseason_i", "postseason_ii")))
            ).all()
        }
        assert playoff_ids
    finally:
        db.close()

    response = client.get("/api/logos/missing")
    assert response.status_code == 200
    missing_tournament_ids = {
        item["entity_id"] for item in response.json()["items"] if item["entity_type"] == "tournament"
    }
    # Plain: no playoff tournament id should be listed as missing a logo
    assert missing_tournament_ids.isdisjoint(playoff_ids)


def test_logos_resolve_api_hit(tmp_path, monkeypatch, client):
    """Resolve endpoint returns logo path and colors when a disk match exists."""
    from backend.config import get_settings

    tournaments_dir = tmp_path / "logos" / "tournaments"
    tournaments_dir.mkdir(parents=True)
    (tournaments_dir / "World_Club_Championship_WCC_0a1b2c_d4e5f6.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    response = client.get(
        "/api/logos/resolve",
        params={
            "folder": "tournaments",
            "name": "World Club Championship",
            "abbreviation": "WCC",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["logo_path"].endswith("World_Club_Championship_WCC_0a1b2c_d4e5f6.png")
    assert payload["color_primary"] == "#0A1B2C"
    assert payload["color_secondary"] == "#D4E5F6"
    assert payload["variants"]["main"].endswith("World_Club_Championship_WCC_0a1b2c_d4e5f6.png")

    clear_logo_caches()


def test_logos_resolve_api_miss(tmp_path, monkeypatch, client):
    """Resolve endpoint returns nulls when no logo file matches."""
    from backend.config import get_settings

    (tmp_path / "logos" / "teams").mkdir(parents=True)

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    response = client.get(
        "/api/logos/resolve",
        params={"folder": "teams", "name": "No Such Team", "nick": "Nowhere"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["logo_path"] is None
    assert payload["color_primary"] is None
    assert payload["color_secondary"] is None
    assert payload["variants"] is None

    clear_logo_caches()


def test_logos_resolve_api_skips_short_name_without_nick(client):
    """Resolve endpoint skips lookup when the name is too short and no nick/abbr is set."""
    response = client.get(
        "/api/logos/resolve",
        params={"folder": "teams", "name": "AB"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["logo_path"] is None
    assert payload["variants"] is None


def test_create_tournament_stores_resolved_logo_path(tmp_path, monkeypatch) -> None:
    """Tournament create persists a resolved logo path when payload omits logo_path."""
    from backend.config import get_settings
    from backend.creation import create_tournament_from_payload

    tournaments_dir = tmp_path / "logos" / "tournaments"
    tournaments_dir.mkdir(parents=True)
    (tournaments_dir / "sim_cup_SCUP_112233_445566.png").write_bytes(b"png")

    settings = get_settings()
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    clear_logo_caches()

    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM Cup",
                "abbreviation": "SCUP",
                "type": "international",
                "phase": "intl_phase_ii",
                "season": 2099,
                "team_source": "national",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "single_elim",
                        "config": {"team_count": 4, "seeded": True},
                    }
                ],
            },
        )
        assert tournament.logo_path is not None
        assert tournament.logo_path.endswith("sim_cup_SCUP_112233_445566.png")
    finally:
        db.rollback()
        db.close()
        clear_logo_caches()
