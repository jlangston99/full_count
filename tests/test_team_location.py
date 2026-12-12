"""FILE GUIDE
This file checks that club teams map to real cities correctly, that team
payloads show city and location labels, and that every seeded club city is
recognized (no unknown locations left in the database).
"""

from __future__ import annotations

from backend.database import SessionLocal
from backend.models import Team
from backend.seed import reset_database
from backend.team_location import list_unmatched_club_cities, resolve_team_city, team_city_label
from backend.team_scope import is_club_team
from sqlalchemy import select


# ---------------------------------------------------------------------------
# Known city lookups
# ---------------------------------------------------------------------------

def test_resolve_known_club_cities() -> None:
    """Major seeded club cities should be recognized as valid geography matches."""
    # Plain: each country/city pair below should resolve as a known location
    assert resolve_team_city("Australia", "Sydney")[1] is True
    assert resolve_team_city("England", "London")[1] is True
    assert resolve_team_city("Vietnam", "Saigon")[1] is True
    assert resolve_team_city("Taiwan", "New Taipei City")[1] is True
    assert resolve_team_city("Myanmar", "Yangon")[1] is True
    assert resolve_team_city("Netherlands", "Amsterdam")[1] is True
    assert resolve_team_city("Hong Kong", "Hong Kong")[1] is True
    assert resolve_team_city("Nigeria", "Lagos")[1] is True
    assert resolve_team_city("India", "Mumbai")[1] is True
    assert resolve_team_city("First Nations", "Syracuse")[1] is True
    assert resolve_team_city("Cambodia", "Phnom Penh")[1] is True
    assert resolve_team_city("Cambodia", "Phnum Pénh")[1] is True
    assert resolve_team_city("USA", "San Antonio / Austin")[1] is True


def test_resolve_sao_tome_and_guernsey_city_variants() -> None:
    """São Tomé / Saint Peter Port variants should match geography capitals."""
    from backend.team_location import nation_capital_city

    assert resolve_team_city("São Tomé & Principe", "São Tomé") == ("São Tomé", True)
    assert resolve_team_city("São Tomé and Príncipe", "São Tomé") == ("São Tomé", True)
    assert resolve_team_city("Sao Tome and Principe", "Sao Tome") == ("São Tomé", True)
    assert nation_capital_city("São Tomé and Príncipe") == "São Tomé"

    assert resolve_team_city("Guernsey", "St. Peter Port") == ("St. Peter Port", True)
    assert resolve_team_city("Guernsey", "Saint Peter Port") == ("St. Peter Port", True)
    assert resolve_team_city("Guernsey", "St Peter Port") == ("St. Peter Port", True)
    assert nation_capital_city("Guernsey") == "St. Peter Port"


def test_resolve_lebanon_tripoli_does_not_steal_libya() -> None:
    """Lebanon Tripoli aliases to Tarabulus as-Sam; Libya Tripoli stays its own city."""
    from backend.team_location import resolve_city_place

    assert resolve_team_city("Lebanon", "Tripoli") == ("Tarabulus as-Sam", True)
    assert resolve_team_city("Libya", "Tripoli") == ("Tripoli", True)
    assert resolve_team_city("Turkmenistan", "Ashgabat") == ("Ashgabat", True)
    assert resolve_team_city("Turkmenistan", "Asgabat") == ("Ashgabat", True)
    assert resolve_team_city("Kazakhstan", "Astana") == ("Astana", True)
    assert resolve_team_city("Kazakhstan", "Nur-Sultan") == ("Astana", True)
    assert resolve_team_city("Tajikistan", "Bokhtar") == ("Bokhtar", True)
    assert resolve_team_city("Tajikistan", "Qurgonteppa") == ("Bokhtar", True)
    assert resolve_team_city("Bangladesh", "Chattogram") == ("Chattagam", True)
    assert resolve_team_city("Uzbekistan", "Samarqand") == ("Samarqand", True)
    assert resolve_team_city("Uzbekistan", "Samarkand") == ("Samarqand", True)
    assert resolve_team_city("Uzbekistan", "Bukhara") == ("Bukhara", True)
    assert resolve_team_city("Uzbekistan", "Buhoro") == ("Bukhara", True)
    assert resolve_team_city("Ethiopia", "Addis Ababa") == ("Addis Ababa", True)
    assert resolve_team_city("Ethiopia", "Addis Abeba") == ("Addis Ababa", True)
    assert resolve_team_city("Bolivia", "Santa Cruz de la Sierra") == (
        "Santa Cruz de la Sierra",
        True,
    )
    # Club short labels from Teams UAT (SIM-524): not always exact CITY names
    assert resolve_team_city("Bolivia", "Santa Cruz") == ("Santa Cruz de la Sierra", True)
    assert resolve_team_city("Marshall Islands", "Majuro") == ("Rita", True)
    # USA Santa Cruz must stay its own city (not Bolivia override / state fallback)
    assert resolve_team_city("USA", "Santa Cruz") == ("Santa Cruz", True)
    # Argentina has a CITY named Santa Cruz under its Santa Cruz state
    assert resolve_team_city("Argentina", "Santa Cruz") == ("Santa Cruz", True)
    assert resolve_team_city("Niger", "Niamey") == ("Niamey", True)
    assert resolve_team_city("Senegal", "Touba") == ("Touba", True)
    assert resolve_team_city("Catalonia", "Lleida") == ("Lleida", True)
    assert resolve_team_city("Catalonia", "Girona") == ("Girona", True)
    assert resolve_team_city("Morocco", "Tangier") == ("Tangier", True)
    assert resolve_team_city("Morocco", "Tanger") == ("Tangier", True)

    lebanon = resolve_city_place("Lebanon", "Tripoli")
    assert lebanon["matched"] is True
    assert lebanon["city"] == "Tarabulus as-Sam"

    libya = resolve_city_place("Libya", "Tripoli")
    assert libya["matched"] is True
    assert libya["city"] == "Tripoli"


def test_place_abbreviations_for_known_cities() -> None:
    """Geography lookups expose state/province and country abbreviations."""
    from backend.team_location import format_location_label, resolve_city_place

    sydney = resolve_city_place("Australia", "Sydney")
    assert sydney["matched"] is True
    assert sydney["region_abbreviation"] == "NSW"
    assert sydney["country_abbreviation"] == "AUS"
    assert (
        format_location_label(
            city="Sydney",
            region_abbreviation=sydney["region_abbreviation"],
            country_abbreviation=sydney["country_abbreviation"],
            country="Australia",
        )
        == "Sydney, NSW, AUS"
    )

    boston = resolve_city_place("USA", "Boston")
    assert boston["matched"] is True
    assert boston["region_abbreviation"] == "MA"
    assert boston["country_abbreviation"] == "USA"

    hill = resolve_city_place("USA", "San Antonio / Austin")
    assert hill["matched"] is True
    assert hill["region_abbreviation"] == "TX"


# ---------------------------------------------------------------------------
# API payloads and display labels
# ---------------------------------------------------------------------------

def test_team_payload_includes_city_fields() -> None:
    """Team data sent to the UI should include city, match flag, and a full location label."""
    reset_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.name == "Sydney"))
        assert team is not None
        assert team.city == "Sydney"
        from backend.serializers import team_payload

        payload = team_payload(team)
        # Plain: Sydney should appear as City, state abbr, country abbr
        assert payload["city"] == "Sydney"
        assert payload["city_geography_match"] is True
        assert payload["location_label"] == "Sydney, NSW, AUS"
        assert payload["region_abbreviation"] == "NSW"
        assert payload["country_abbreviation"] == "AUS"
    finally:
        db.close()


def test_seed_city_overrides_use_ui_labels() -> None:
    """Some teams use display-friendly city names that differ from raw seed text."""
    reset_database()
    db = SessionLocal()
    try:
        eko = db.scalar(select(Team).where(Team.abbreviation == "EKO"))
        phnom = db.scalar(select(Team).where(Team.abbreviation == "PPH"))
        hill = db.scalar(select(Team).where(Team.abbreviation == "HCS"))
        # Plain: abbreviated teams should show the user-facing city labels
        assert eko is not None and team_city_label(eko) == "Lagos"
        assert phnom is not None and team_city_label(phnom) == "Phnom Penh"
        assert hill is not None and team_city_label(hill) == "San Antonio / Austin"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Teams page unmatched banner path (SIM-524)
# ---------------------------------------------------------------------------

def test_teams_page_sim524_cities_match_via_payload_fields() -> None:
    """Teams.jsx banners on city_geography_match=false from team_location_fields."""
    from types import SimpleNamespace

    from backend.team_location import team_location_fields

    clubs = [
        ("Turkmenistan", "Ashgabat"),
        ("Kazakhstan", "Astana"),
        ("Tajikistan", "Bokhtar"),
        ("Marshall Islands", "Majuro"),
        ("Uzbekistan", "Samarqand"),
        ("Bolivia", "Santa Cruz"),
    ]
    unmatched: list[str] = []
    for country, city in clubs:
        team = SimpleNamespace(
            country=country,
            city=city,
            name=city,
            nick_name="Club",
            league_id=1,
            home_venue_policy="own",
            abbreviation="X",
        )
        fields = team_location_fields(team)
        if fields["city_geography_match"] is not True:
            unmatched.append(city)
    assert unmatched == []


# ---------------------------------------------------------------------------
# Data quality — no unmatched cities after seed
# ---------------------------------------------------------------------------

def test_audit_unmatched_cities_report() -> None:
    """After a fresh seed, every club team city should match the geography tables."""
    reset_database()
    db = SessionLocal()
    try:
        clubs = [team for team in db.scalars(select(Team)).all() if is_club_team(team)]
        unmatched = list_unmatched_club_cities(clubs)
        # Plain: there should be zero clubs with unknown cities
        assert len(unmatched) == 0
    finally:
        db.close()
