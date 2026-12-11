"""FILE GUIDE
Multi-nationality: secondary citizenship assignment from second_nations rules,
national-team eligibility for primary or secondary, and a couple generation cases.
"""

from __future__ import annotations

import random
from types import SimpleNamespace

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Nation, Player, Team
from backend.names_parser import OOTPNameGenerator
from backend.roster_utils import active_players_for_team
from backend.second_nations import (
    assign_birth_city_secondary_nation,
    assign_nationalities,
    choose_city_secondary_nation,
    choose_secondary_nation,
    load_city_second_nation_rules,
    load_second_nation_rules,
    rules_by_primary_source_id,
)
from backend.seed import seed_database
from backend.sim.national_entries import get_or_create_national_team
from backend.serializers import player_payload


# ---------------------------------------------------------------------------
# Rules / model helpers
# ---------------------------------------------------------------------------

def test_second_nation_rules_cover_user_examples() -> None:
    """CSV + supplemental rules should encode the key diaspora / territory pairs."""
    by_primary = rules_by_primary_source_id()
    assert load_second_nation_rules()

    # Tahiti & French Polynesia → France (100%)
    tahiti = by_primary[188]
    assert any(rule.second_source_id == 70 and rule.pct >= 100 for rule in tahiti)

    # Greenland → Denmark (100%)
    greenland = by_primary[250]
    assert any(rule.second_source_id == 53 and rule.pct >= 100 for rule in greenland)

    # Afro-French style: Algeria → France
    algeria = by_primary[3]
    assert any(rule.second_source_id == 70 for rule in algeria)

    # Mexican-Americans: Mexico → USA (supplemental) and USA → Mexico (CSV)
    mexico = by_primary[124]
    assert any(rule.second_source_id == 206 for rule in mexico)
    usa = by_primary[206]
    assert any(rule.second_source_id == 124 for rule in usa)

    # First Nations ↔ USA / Canada
    first_nations = by_primary[254]
    assert {rule.second_source_id for rule in first_nations} >= {206, 36}

    # India ↔ England
    india = by_primary[90]
    assert any(rule.second_source_id == 61 for rule in india)


def test_territory_always_gets_secondary_nation() -> None:
    """100% territory rules always assign a secondary; other hits use weighted choice."""
    generator = OOTPNameGenerator()
    generator.ensure_loaded()
    greenland = generator.get_nation("Greenland")
    tahiti = generator.get_nation("Tahiti & French Polynesia")
    assert greenland is not None and tahiti is not None

    for seed in range(20):
        choice = choose_secondary_nation(greenland, generator, rng=random.Random(seed))
        assert choice is not None
        assert choice.profile.name in {"Denmark", "Vatican City"}

    for seed in range(20):
        choice = choose_secondary_nation(tahiti, generator, rng=random.Random(seed))
        assert choice is not None
        assert choice.profile.name == "France"


def test_player_payload_lists_both_nationalities() -> None:
    """Serializer exposes nationalities[] with primary + secondary labels."""
    player = Player(
        id=1,
        name="Test Dual",
        team_id=None,
        nation_id=10,
        secondary_nation_id=20,
        position="CF",
        age=25,
        debut_age=20,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
    )
    primary = Nation(id=10, name="Mexico", abbreviation="MEX", baseball_quality=4, population=1)
    secondary = Nation(id=20, name="USA", abbreviation="USA", baseball_quality=6, population=1)
    payload = player_payload(player, nation=primary, secondary_nation=secondary)
    assert payload["nation_id"] == 10
    assert payload["secondary_nation_id"] == 20
    assert payload["nationality"] == "Mexico / USA"
    assert payload["secondary_nationality"] == "USA"
    assert [entry["name"] for entry in payload["nationalities"]] == ["Mexico", "USA"]
    assert payload["nationalities"][0]["primary"] is True
    assert payload["nationalities"][1]["primary"] is False


# ---------------------------------------------------------------------------
# Eligibility + first call-up lock
# ---------------------------------------------------------------------------

def test_national_eligibility_includes_secondary_nation() -> None:
    """A player with secondary citizenship is eligible for that national team."""
    seed_database()
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None

        player = Player(
            name="Dual Citizen Test",
            team_id=None,
            nation_id=mexico.id,
            secondary_nation_id=usa.id,
            position="SS",
            age=24,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
            max_pot=50,
        )
        db.add(player)
        db.flush()

        usa_team = get_or_create_national_team(db, usa)
        mexico_team = get_or_create_national_team(db, mexico)
        usa_pool = active_players_for_team(db, usa_team)
        mexico_pool = active_players_for_team(db, mexico_team)
        assert any(row.id == player.id for row in usa_pool)
        assert any(row.id == player.id for row in mexico_pool)
    finally:
        db.rollback()
        db.close()


def test_first_nt_callup_locks_and_rejects_other_nation() -> None:
    """Dual-eligible until first call-up; then only the locking nation remains eligible."""
    from backend.roster_utils import lock_player_to_national_team, player_eligible_for_nation

    seed_database()
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None

        player = Player(
            name="Lock Dual Citizen",
            team_id=None,
            nation_id=mexico.id,
            secondary_nation_id=usa.id,
            nt_locked_nation_id=None,
            position="2B",
            age=26,
            debut_age=21,
            peak_age=29,
            bats="R",
            throws="R",
            is_active=True,
            max_pot=55,
        )
        db.add(player)
        db.flush()

        usa_team = get_or_create_national_team(db, usa)
        mexico_team = get_or_create_national_team(db, mexico)

        assert player_eligible_for_nation(player, mexico.id)
        assert player_eligible_for_nation(player, usa.id)
        assert any(row.id == player.id for row in active_players_for_team(db, usa_team))
        assert any(row.id == player.id for row in active_players_for_team(db, mexico_team))

        # First call-up for USA locks; cannot switch later.
        assert lock_player_to_national_team(player, usa.id) is True
        db.flush()
        assert player.nt_locked_nation_id == usa.id
        assert lock_player_to_national_team(player, mexico.id) is False
        assert player.nt_locked_nation_id == usa.id

        assert player_eligible_for_nation(player, usa.id)
        assert not player_eligible_for_nation(player, mexico.id)
        assert any(row.id == player.id for row in active_players_for_team(db, usa_team))
        assert all(row.id != player.id for row in active_players_for_team(db, mexico_team))

        # Heritage fields remain for display.
        assert player.nation_id == mexico.id
        assert player.secondary_nation_id == usa.id
        payload = player_payload(player, nation=mexico, secondary_nation=usa)
        assert payload["national_team_locked"] is True
        assert payload["nt_locked_nation_id"] == usa.id
        assert [entry["name"] for entry in payload["nationalities"]] == ["Mexico", "USA"]
    finally:
        db.rollback()
        db.close()


def test_build_lineup_locks_dual_national_on_first_nt_selection() -> None:
    """build_lineup for a national team locks selected dual nationals to that nation."""
    from backend.models import League, PlayerSkills, PlayerSeasonStats
    from backend.sim.engine import build_lineup

    seed_database()
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None
        usa_team = get_or_create_national_team(db, usa)
        mexico_team = get_or_create_national_team(db, mexico)

        # High-rated dual nationals so they win USA lineup spots over club pool.
        created: list[Player] = []
        for index, position in enumerate(
            ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "RP", "CL"]
        ):
            is_pitcher = position in {"SP", "RP", "CL"}
            player = Player(
                name=f"USA Dual {index}",
                team_id=None,
                nation_id=mexico.id,
                secondary_nation_id=usa.id,
                nt_locked_nation_id=None,
                position=position,
                age=25,
                debut_age=20,
                peak_age=29,
                bats="R",
                throws="R",
                is_active=True,
                max_pot=99,
            )
            db.add(player)
            db.flush()
            db.add(
                PlayerSkills(
                    player_id=player.id,
                    season=2000,
                    contact=None if is_pitcher else 99,
                    power=None if is_pitcher else 99,
                    eye=None if is_pitcher else 99,
                    speed=None if is_pitcher else 99,
                    velocity=99 if is_pitcher else None,
                    control=99 if is_pitcher else None,
                    stuff=99 if is_pitcher else None,
                    stamina=99 if is_pitcher else None,
                    defense=99,
                    overall=99,
                )
            )
            db.add(PlayerSeasonStats(player_id=player.id, season=2000, team_id=None, ops=2.0, ops_plus=300))
            created.append(player)
        db.flush()

        # Synthetic DH league for lineup builder.
        league = League(
            name="NT Lock Test League",
            abbreviation="NTL",
            region="World",
            type="test",
            level="None",
            uses_dh=True,
            max_teams_per_division=4,
        )
        db.add(league)
        db.flush()

        build_lineup(db, usa_team, league, 2000, None)
        db.flush()

        locked = [player for player in created if player.nt_locked_nation_id == usa.id]
        assert locked, "at least one dual national should lock on USA lineup selection"
        for player in locked:
            assert player.nt_locked_nation_id == usa.id
            assert all(row.id != player.id for row in active_players_for_team(db, mexico_team))
            assert any(row.id == player.id for row in active_players_for_team(db, usa_team))
    finally:
        db.rollback()
        db.close()


# ---------------------------------------------------------------------------
# Generation assignment (DB ids)
# ---------------------------------------------------------------------------

def test_assign_nationalities_maps_db_ids_for_greenland() -> None:
    """assign_nationalities returns Greenland primary + Denmark secondary DB ids."""
    seed_database()
    db = SessionLocal()
    try:
        generator = OOTPNameGenerator()
        generator.ensure_loaded()
        nations = {row.name: row for row in db.scalars(select(Nation)).all()}
        greenland = generator.get_nation("Greenland")
        assert greenland is not None

        nation_id, secondary_id, name_profile, secondary_profile = assign_nationalities(
            greenland, generator, nations, rng=random.Random(1)
        )
        assert nation_id == nations["Greenland"].id
        assert secondary_id == nations["Denmark"].id
        assert secondary_profile is not None
        assert secondary_profile.name == "Denmark"
        # Faroe/Greenland-style rows use Denmark names when use_name is set on related rules;
        # Greenland CSV use_name=0 so name profile stays Greenland.
        assert name_profile.name in {"Greenland", "Denmark"}
    finally:
        db.close()


def test_sim510_explicit_vatican_and_israel_rules() -> None:
    """Approved finite origin table is exact; no broad/TBD geography rows."""
    by_primary = rules_by_primary_source_id()
    latam = {
        7, 8, 9, 11, 15, 18, 21, 23, 25, 28, 29, 38, 41, 44, 47, 49, 55,
        56, 58, 60, 71, 77, 78, 80, 83, 84, 86, 97, 120, 124, 136, 145,
        147, 148, 151, 158, 160, 180, 181, 183, 197, 202, 207, 210, 231,
        232, 235, 236, 242, 243, 244, 250, 254, 261, 262, 263,
    }
    europe = {
        2, 5, 10, 13, 14, 19, 20, 26, 31, 48, 50, 51, 53, 61, 64, 66,
        67, 69, 70, 73, 74, 76, 85, 88, 89, 95, 100, 105, 110, 111, 112,
        119, 125, 140, 141, 149, 150, 153, 155, 156, 162, 164, 166, 171,
        172, 178, 185, 186, 199, 204, 212, 223, 227, 230, 234, 240, 241,
        245, 246, 247, 248, 257, 258, 264,
    }
    africa = {
        3, 6, 22, 27, 32, 33, 35, 37, 39, 40, 45, 54, 59, 62, 63, 65,
        72, 75, 81, 82, 96, 101, 107, 108, 109, 114, 115, 118, 121, 122,
        123, 128, 129, 131, 137, 138, 154, 157, 165, 167, 168, 173, 175,
        176, 182, 184, 190, 192, 193, 195, 198, 203, 215, 216, 218, 228,
        233, 249, 255, 256,
    }
    assert len(latam) == 56
    assert len(europe) == 64
    assert len(africa) == 60

    for primary_id in latam:
        assert any(
            rule.second_source_id == 225 and rule.pct == 80 and not rule.use_name
            for rule in by_primary[primary_id]
        )
    for primary_id in europe - {95}:
        assert any(
            rule.second_source_id == 225 and rule.pct == 40 and not rule.use_name
            for rule in by_primary[primary_id]
        )
    for primary_id in africa:
        assert any(
            rule.second_source_id == 225 and rule.pct == 20 and not rule.use_name
            for rule in by_primary[primary_id]
        )

    italy = [rule for rule in by_primary[95] if rule.second_source_id == 225]
    assert {(rule.pct, rule.use_name) for rule in italy} == {(90, False)}
    france = [rule for rule in by_primary[70] if rule.second_source_id == 225]
    assert {(rule.pct, rule.use_name) for rule in france} == {(40, False)}
    assert any(
        rule.second_source_id == 225 and rule.pct == 25 and not rule.use_name
        for rule in by_primary[206]
    )
    usa_israel = [rule for rule in by_primary[206] if rule.second_source_id == 94]
    assert len(usa_israel) == 1
    assert usa_israel[0].pct == 2
    assert usa_israel[0].use_name is False
    assert any(
        rule.second_source_id == 95 and rule.pct == 5 and not rule.use_name
        for rule in by_primary[225]
    )


def test_sim510_seeded_generation_assignments() -> None:
    """Seeded nation rolls remain repeatable and use approved rates."""
    generator = OOTPNameGenerator()
    generator.ensure_loaded()

    italy = generator.get_nation("Italy")
    usa = generator.get_nation("USA")
    assert italy is not None and usa is not None
    for seed in (0, 1, 3):
        first = choose_secondary_nation(italy, generator, rng=random.Random(seed))
        second = choose_secondary_nation(italy, generator, rng=random.Random(seed))
        assert first is not None and first.profile.name == "Vatican City"
        assert second is not None and second.profile.name == "Vatican City"
        assert first.use_name is False
    # The direct Italy 90% row overrides the Europe-wide 40% row; it does not
    # stack into an effective 94%. Seed 15 misses the 90% roll but would have
    # hit a second 40% roll (0.9652, then 0.0117) under the old stacked path.
    for seed in (15, 22, 52):
        assert choose_secondary_nation(italy, generator, rng=random.Random(seed)) is None
    for seed in (27, 72, 139):
        choice = choose_secondary_nation(usa, generator, rng=random.Random(seed))
        assert choice is not None and choice.profile.name == "Israel"
        assert choice.use_name is False


def test_sim510_nyc_city_rule_is_narrow_and_seeded() -> None:
    """Only USA-primary players born in NYC get the 10% city-level rule."""
    rules = load_city_second_nation_rules()
    assert len(rules) == 1
    rule = rules[0]
    assert rule.city_source_id == 55211
    assert rule.nation_source_id == 206
    assert rule.city_name == "New York"
    assert rule.state_name == "New York"
    assert rule.second_source_id == 94
    assert rule.pct == 10
    assert rule.use_name is False

    generator = OOTPNameGenerator()
    generator.ensure_loaded()
    for seed in (31, 32, 43):
        first = choose_city_secondary_nation(
            primary_source_id=206,
            birth_city="New York",
            birth_state="New York",
            generator=generator,
            rng=random.Random(seed),
        )
        second = choose_city_secondary_nation(
            primary_source_id=206,
            birth_city="New York",
            birth_state="New York",
            generator=generator,
            rng=random.Random(seed),
        )
        assert first is not None and first.profile.name == "Israel"
        assert second is not None and second.profile.name == "Israel"
        assert first.use_name is False

    assert choose_city_secondary_nation(
        primary_source_id=206,
        birth_city="New York",
        birth_state="New York",
        generator=generator,
        rng=random.Random(0),
    ) is None
    assert choose_city_secondary_nation(
        primary_source_id=206,
        birth_city="Boston",
        birth_state="Massachusetts",
        generator=generator,
        rng=random.Random(31),
    ) is None
    assert choose_city_secondary_nation(
        primary_source_id=36,
        birth_city="New York",
        birth_state="New York",
        generator=generator,
        rng=random.Random(31),
    ) is None


def test_sim510_city_secondary_never_replaces_existing_nation() -> None:
    generator = OOTPNameGenerator()
    generator.ensure_loaded()
    nations = {"Israel": SimpleNamespace(id=94)}
    player = SimpleNamespace(
        secondary_nation_id=None,
        birth_city="New York",
        birth_state="New York",
    )
    choice = assign_birth_city_secondary_nation(
        player,
        primary_source_id=206,
        generator=generator,
        nations_by_name=nations,
        rng=random.Random(31),
    )
    assert choice is not None and choice.profile.name == "Israel"
    assert player.secondary_nation_id == 94

    already_dual = SimpleNamespace(
        secondary_nation_id=70,
        birth_city="New York",
        birth_state="New York",
    )
    assert assign_birth_city_secondary_nation(
        already_dual,
        primary_source_id=206,
        generator=generator,
        nations_by_name=nations,
        rng=random.Random(31),
    ) is None
    assert already_dual.secondary_nation_id == 70
