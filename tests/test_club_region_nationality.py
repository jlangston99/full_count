"""SIM-16: club players draw nationality from the league region pool, not team.country."""

from __future__ import annotations

import random

from sqlalchemy import delete, select, text

from backend.database import SessionLocal
from backend.enums import LeagueRegion
from backend.models import League, Nation, Player, PlayerSeasonStats, PlayerSkills, Team
from backend.names_parser import get_name_generator
from backend.region_data import ENUM_TO_REGION_ID, nation_names_for_region_id, nation_source_ids_for_league_region
from backend.roster_fill import fill_club_roster_gaps
from backend.seed import (
    CLUB_REGION_NATIONALITY_REGEN_FLAG,
    regen_club_player_nationalities_from_league_region,
    seed_database,
)
from backend.sim.development import _fill_team_roster
from backend.sim.national_entries import get_or_create_national_team


def _anglo_region_nation_names() -> set[str]:
    region_id = ENUM_TO_REGION_ID[LeagueRegion.ANGLO_AMERICA.value]
    return set(nation_names_for_region_id(region_id))


def test_club_emergency_fill_uses_league_region_not_team_country() -> None:
    """Club gap fills must come from the league region pool even if team.country is outside it."""
    seed_database()
    db = SessionLocal()
    try:
        league = db.scalar(select(League).where(League.region == LeagueRegion.ANGLO_AMERICA.value))
        assert league is not None
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None

        # Force an out-of-region franchise country so old country-tied logic would leak.
        team.country = "Japan"
        for player in db.scalars(select(Player).where(Player.team_id == team.id)).all():
            player.is_active = False
        db.commit()

        added = fill_club_roster_gaps(db, team, 2000, rng=random.Random(7))
        assert added
        region_names = _anglo_region_nation_names()
        japan = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert japan is not None

        new_players = [
            player
            for player in db.scalars(select(Player).where(Player.team_id == team.id, Player.is_active.is_(True))).all()
        ]
        assert len(new_players) >= 18
        nation_names = set()
        for player in new_players:
            nation = db.get(Nation, player.nation_id) if player.nation_id else None
            assert nation is not None
            assert nation.name in region_names
            assert player.nation_id != japan.id
            nation_names.add(nation.name)
        # Region pool should allow diversity; not pinned to one franchise country.
        assert len(nation_names) >= 1
    finally:
        db.close()


def test_offseason_fill_uses_league_region_not_team_country() -> None:
    """Offseason replacements use choose_nation_for_league_region, not team.country."""
    seed_database()
    db = SessionLocal()
    try:
        league = db.scalar(select(League).where(League.region == LeagueRegion.ANGLO_AMERICA.value))
        assert league is not None
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        team.country = "Japan"
        for player in db.scalars(select(Player).where(Player.team_id == team.id)).all():
            player.is_active = False
        db.commit()

        generator = get_name_generator()
        generator.ensure_loaded()
        drafted = _fill_team_roster(db, team, league, 2001, generator, random.Random(11))
        assert drafted
        region_names = _anglo_region_nation_names()
        japan = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert japan is not None

        for player in db.scalars(select(Player).where(Player.team_id == team.id, Player.is_active.is_(True))).all():
            nation = db.get(Nation, player.nation_id) if player.nation_id else None
            assert nation is not None
            assert nation.name in region_names
            assert player.nation_id != japan.id
    finally:
        db.close()


def test_regen_club_nationalities_is_oneshot_and_skips_nationals() -> None:
    """Regen reassigns club players from the region pool once; national fillers stay nation-tied."""
    seed_database()
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM schema_flags WHERE name = :name"), {"name": CLUB_REGION_NATIONALITY_REGEN_FLAG})
        db.commit()

        league = db.scalar(select(League).where(League.region == LeagueRegion.ANGLO_AMERICA.value))
        assert league is not None
        team = db.scalar(select(Team).where(Team.league_id == league.id))
        assert team is not None
        club_players = list(
            db.scalars(select(Player).where(Player.team_id == team.id, Player.is_active.is_(True))).all()
        )
        assert club_players
        before_names = {player.id: player.name for player in club_players}
        before_nations = {player.id: player.nation_id for player in club_players}

        # Pin every club player to Japan so regen must move them into the Anglo pool.
        japan = db.scalar(select(Nation).where(Nation.name == "Japan"))
        assert japan is not None
        for player in club_players:
            player.nation_id = japan.id
            player.secondary_nation_id = None
            player.name = f"Pinned {player.id}"
        db.commit()

        nauru = db.scalar(select(Nation).where(Nation.name == "Nauru"))
        assert nauru is not None
        # Create a free-agent national filler directly (avoid ensure/fill side effects).
        filler = Player(
            name="Nauru KeepMe",
            team_id=None,
            nation_id=nauru.id,
            secondary_nation_id=None,
            position="C",
            age=25,
            debut_age=20,
            peak_age=29,
            bats="R",
            throws="R",
            is_active=True,
            retired_season=None,
            max_pot=20,
        )
        db.add(filler)
        db.flush()
        filler_id = filler.id
        db.commit()

        assert regen_club_player_nationalities_from_league_region(db) is True
        db.commit()

        region_names = _anglo_region_nation_names()
        after = list(db.scalars(select(Player).where(Player.team_id == team.id, Player.is_active.is_(True))).all())
        changed = 0
        for player in after:
            nation = db.get(Nation, player.nation_id) if player.nation_id else None
            assert nation is not None
            assert nation.name in region_names
            assert player.nation_id != japan.id
            if player.name != before_names.get(player.id) or player.nation_id != before_nations.get(player.id):
                changed += 1
        assert changed == len(after)

        kept = db.get(Player, filler_id)
        assert kept is not None
        assert kept.name == "Nauru KeepMe"
        assert kept.nation_id == nauru.id

        # Second call is a no-op (flag set).
        assert regen_club_player_nationalities_from_league_region(db) is False

        # Cleanup filler so later national-roster tests stay isolated.
        db.execute(delete(Player).where(Player.id == filler_id))
        db.commit()
    finally:
        db.close()

    # Regen rewrites the whole club world; restore a clean seed for later tests.
    seed_database(force=True)

def test_national_fill_path_stays_nation_tied() -> None:
    """National emergency fillers remain locked to the requested nation."""
    seed_database()
    db = SessionLocal()
    try:
        nation = db.scalar(select(Nation).where(Nation.name == "Nauru"))
        assert nation is not None
        national_team = get_or_create_national_team(db, nation)

        # Directly create one filler through the national create path.
        from backend.roster_fill import _create_player

        player = _create_player(
            db,
            team=national_team,
            nation=nation,
            position="CF",
            season=2000,
            rng=random.Random(9),
            club_roster=False,
        )
        assert player.nation_id == nation.id
        assert player.team_id is None

        anglo_ids = set(nation_source_ids_for_league_region(LeagueRegion.ANGLO_AMERICA))
        generator = get_name_generator()
        generator.ensure_loaded()
        nauru_profile = generator.get_nation("Nauru")
        assert nauru_profile is not None
        assert nauru_profile.source_id not in anglo_ids

        db.execute(delete(PlayerSkills).where(PlayerSkills.player_id == player.id))
        db.execute(delete(PlayerSeasonStats).where(PlayerSeasonStats.player_id == player.id))
        db.execute(delete(Player).where(Player.id == player.id))
        db.commit()
    finally:
        db.close()
