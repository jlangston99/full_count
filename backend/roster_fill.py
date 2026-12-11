from __future__ import annotations

"""
FILE GUIDE — fill incomplete rosters
====================================
What this file does:
    Adds placeholder or generated players when a team cannot field a legal lineup
    (9 hitters + 1 pitcher minimum). National teams get weak filler players;
    clubs get proper debut skill distributions.

Who calls it:
    Simulation engine before games when roster counts are too low.

Key concepts:
    - TARGET_ROSTER_SHAPE: standard 18-man roster by position.
    - flat_skills_20: emergency national team fillers rated 20 overall.
"""

import os
import random
from collections import Counter

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.sim.career_curve import birth_date_for_season_age

from backend.models import Nation, Player, PlayerSeasonStats, PlayerSkills, Team
from backend.names_parser import get_name_generator
from backend.nation_quality import (
    club_team_rows_for_proximity,
    max_pot_for_nation,
    nation_rows_for_proximity,
    neighbor_qualities_by_region,
)
from backend.region_data import league_region_for_nation_name
from backend.roster_utils import active_players_for_team, resolve_nation_for_team
from backend.birthplaces import assign_player_birthplace
from backend.second_nations import assign_birth_city_secondary_nation, assign_nationalities
from backend.sim.free_agent_preferences import fork_rng, generate_preferences

TARGET_ROSTER_SHAPE = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "SP", "SP", "SP", "RP", "RP", "RP", "CL"]


def clamp(value: int | float, low: int, high: int) -> int:
    """Clamp a value to an integer range."""
    return max(low, min(high, int(round(value))))



def flat_skills_20(position: str) -> dict[str, int | None]:
    """Generate filler skills with every rated attribute at 20."""
    if position in {"SP", "RP", "CL"}:
        skill_row = {
            "contact": None,
            "power": None,
            "eye": None,
            "speed": None,
            "velocity": 20,
            "control": 20,
            "stuff": 20,
            "stamina": 20,
            "defense": 20,
            "field_range": 20,
            "arm": 20,
            "glove": 20,
        }
    else:
        skill_row = {
            "contact": 20,
            "power": 20,
            "eye": 20,
            "speed": 20,
            "velocity": None,
            "control": None,
            "stuff": None,
            "stamina": None,
            "defense": 20,
            "field_range": 20,
            "arm": 20,
            "glove": 20,
        }
    skill_row["overall"] = 20
    return skill_row


def _can_field_lineup(players: list[Player]) -> bool:
    if not players:
        return False
    hitters = [player for player in players if player.position not in {"SP", "RP", "CL"}]
    pitchers = [player for player in players if player.position in {"SP", "RP", "CL"}]
    return len(hitters) >= 9 and len(pitchers) >= 1


def _position_gaps(players: list[Player]) -> Counter[str]:
    counts = Counter(player.position for player in players)
    target = Counter(TARGET_ROSTER_SHAPE)
    gaps: Counter[str] = Counter()
    for position, needed in target.items():
        missing = needed - counts.get(position, 0)
        if missing > 0:
            gaps[position] = missing
    return gaps


def _create_player(
    db: Session,
    *,
    team: Team,
    nation: Nation | None,
    position: str,
    season: int,
    rng: random.Random,
    club_roster: bool,
    neighbors_by_id: dict | None = None,
    nations_by_name: dict[str, Nation] | None = None,
    league_region: str | None = None,
    flush_skills: bool = True,
) -> Player:
    generator = get_name_generator()
    if nation is not None:
        # National-team fillers stay nation-tied.
        profile = generator.get_nation(nation.name) or _fallback_profile(nation)
    elif club_roster:
        # Club emergency fills use the league region pool (not team.country).
        profile = generator.choose_nation_for_league_region(league_region or "WORLD", rng=rng)
    else:
        _name_unused, profile = generator.generate_name_for_country(team.country, fallback_region="WORLD", rng=rng)

    nation_lookup = nations_by_name
    if nation_lookup is None:
        nation_lookup = {row.name: row for row in db.scalars(select(Nation)).all()}
    nation_id, secondary_nation_id, name_profile, secondary_profile = assign_nationalities(
        profile, generator, nation_lookup, rng=rng
    )
    name, _ = generator.generate_name_for_nation(name_profile, rng=rng)
    if nation is None:
        nation = nation_lookup.get(profile.name)

    debut_age = clamp(rng.normalvariate(24, 4), 18, 32)
    peak_age = clamp(rng.normalvariate(29, 2), max(26, debut_age), 35)
    bats = "S" if position == "DH" and rng.random() < 0.12 else ("L" if rng.random() < 0.28 else "R")
    throws = "L" if position in {"SP", "RP", "CL"} and rng.random() < 0.22 else "R"
    neighbor_qualities: list[int] = []
    if nation is not None:
        lookup = neighbors_by_id
        if lookup is None:
            nation_rows = db.scalars(select(Nation)).all()
            club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
            lookup = neighbor_qualities_by_region(
                nation_rows_for_proximity(
                    nation_rows,
                    league_region_for_name=league_region_for_nation_name,
                ),
                teams=club_team_rows_for_proximity(club_teams),
            )
        neighbor_qualities = lookup.get(nation.id, [])
    player_max_pot = max_pot_for_nation(
        stored_quality=nation.baseball_quality if nation is not None else 0,
        population=nation.population if nation is not None else 0,
        gdp_per_capita=getattr(nation, "gdp_per_capita", 0) if nation is not None else 0,
        neighbor_stored_qualities=neighbor_qualities,
    )
    from backend.two_way import roll_two_way

    # National-team emergency fillers stay one-way flat-20; club fills can be two-way.
    two_way = bool(club_roster and roll_two_way(rng))
    player = Player(
        name=name,
        team_id=team.id if club_roster else None,
        nation_id=nation_id if nation_id is not None else (nation.id if nation is not None else None),
        secondary_nation_id=secondary_nation_id,
        position=position,
        age=debut_age,
        debut_age=debut_age,
        peak_age=peak_age,
        bats=bats,
        throws=throws,
        is_active=True,
        retired_season=None,
        is_two_way=two_way,
        max_pot=player_max_pot,
        birth_date=birth_date_for_season_age(int(debut_age), season),
        fa_preferences=generate_preferences(fork_rng(rng)).to_dict(),
    )
    assign_player_birthplace(
        player,
        birth_source_id=profile.source_id,
        heritage_source_id=secondary_profile.source_id if secondary_profile else None,
        rng=rng,
    )
    assign_birth_city_secondary_nation(
        player,
        primary_source_id=profile.source_id,
        generator=generator,
        nations_by_name=nation_lookup,
        rng=rng,
    )
    db.add(player)
    db.flush()
    if not club_roster:
        skills = flat_skills_20(position)
    else:
        skills = _club_debut_skills(position, rng, max_pot=player_max_pot, two_way=two_way)
    db.add(PlayerSkills(player_id=player.id, season=season, **skills))
    db.add(
        PlayerSeasonStats(
            player_id=player.id,
            season=season,
            team_id=team.id if club_roster else None,
        )
    )
    if flush_skills:
        db.flush()
    return player


def _fallback_profile(nation: Nation):
    from backend.names_parser import NationProfile

    return NationProfile(
        source_id=0,
        name=nation.name,
        abbreviation=nation.abbreviation or nation.name[:3].upper(),
        continent=nation.continent or "World",
        region_code=nation.region or "WORLD",
        baseball_quality=nation.baseball_quality or 0,
        population=max(1, nation.population or 1),
        primary_etid=nation.etid,
        ethnicity_weights=(),
    )


def _club_debut_skills(
    position: str, rng: random.Random, *, max_pot: int = 80, two_way: bool = False
) -> dict[str, int | None]:
    from backend.sim.development import _debut_skill_row

    return _debut_skill_row(position, rng, max_pot=max_pot, two_way=two_way)


def _neighbors_lookup(db: Session) -> dict:
    nation_rows = db.scalars(select(Nation)).all()
    club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    return neighbor_qualities_by_region(
        nation_rows_for_proximity(
            nation_rows,
            league_region_for_name=league_region_for_nation_name,
        ),
        teams=club_team_rows_for_proximity(club_teams),
    )


def fill_club_roster_gaps(
    db: Session,
    team: Team,
    season: int,
    rng: random.Random | None = None,
) -> list[str]:
    rng = rng or random.Random()
    players = list(
        db.scalars(select(Player).where(and_(Player.team_id == team.id, Player.is_active.is_(True)))).all()
    )
    # SIM-310: a called-up player still occupies a roster spot, but the club
    # needs a body who can actually play.
    from backend.sim.nt_duty import exclude_on_nt_duty

    players = exclude_on_nt_duty(players)
    # SIM-301: lineup eligibility uses the active list; gap fill still sees everyone.
    from backend.roster_limits import (
        RosterLimitError,
        choose_list_for_new_player,
        count_roster,
        pack_for_team,
    )

    pack = pack_for_team(db, team)
    if _can_field_lineup(players):
        gaps = _position_gaps(players)
        if not gaps:
            return []
    else:
        gaps = _position_gaps(players)

    added: list[str] = []
    league = team.league
    league_region = league.region if league is not None else "WORLD"
    neighbors_by_id = _neighbors_lookup(db)
    nations_by_name = {row.name: row for row in db.scalars(select(Nation)).all()}
    for position, count in gaps.items():
        for _ in range(count):
            counts = count_roster(
                list(
                    db.scalars(
                        select(Player).where(and_(Player.team_id == team.id, Player.is_active.is_(True)))
                    ).all()
                )
            )
            try:
                roster_list = choose_list_for_new_player(
                    pack, counts, as_pitcher=position in {"SP", "RP", "CL"}
                )
            except RosterLimitError:
                # Caps full — stop inventing players rather than deleting anyone.
                return added
            player = _create_player(
                db,
                team=team,
                nation=None,
                position=position,
                season=season,
                rng=rng,
                club_roster=True,
                neighbors_by_id=neighbors_by_id,
                nations_by_name=nations_by_name,
                league_region=league_region,
                flush_skills=False,
            )
            player.roster_list = roster_list
            added.append(f"{player.name} ({position})")
    if added:
        db.flush()
    return added


def fill_national_roster_gaps(
    db: Session,
    team: Team,
    season: int,
    rng: random.Random | None = None,
) -> list[str]:
    """Top up a national pool from club players of that nationality; add flat-20 fillers if needed."""
    rng = rng or random.Random()
    nation = resolve_nation_for_team(db, team)
    if nation is None:
        return []

    players = active_players_for_team(db, team)
    if _can_field_lineup(players):
        gaps = _position_gaps(players)
        if not gaps:
            return []
    else:
        gaps = _position_gaps(players)

    added: list[str] = []
    neighbors_by_id = _neighbors_lookup(db)
    nations_by_name = {row.name: row for row in db.scalars(select(Nation)).all()}
    for position, count in gaps.items():
        for _ in range(count):
            player = _create_player(
                db,
                team=team,
                nation=nation,
                position=position,
                season=season,
                rng=rng,
                club_roster=False,
                neighbors_by_id=neighbors_by_id,
                nations_by_name=nations_by_name,
            )
            added.append(f"{player.name} ({position})")
    return added


def ensure_roster_for_lineup(
    db: Session,
    team: Team,
    season: int,
    rng: random.Random | None = None,
) -> list[str]:
    """Ensure a team can field a lineup; return names of players added."""
    # SIM-41 parallel day workers must not write SQLite (parent is sole writer).
    if os.environ.get("OOTP_SIM_WORKER_READONLY") == "1":
        return []

    if team.league_id is None:
        players = active_players_for_team(db, team)
    else:
        from backend.sim.nt_duty import exclude_on_nt_duty, sync_national_tournament_duty

        sync_national_tournament_duty(db, season)
        players = exclude_on_nt_duty(
            list(
                db.scalars(
                    select(Player).where(and_(Player.team_id == team.id, Player.is_active.is_(True)))
                ).all()
            )
        )
    if _can_field_lineup(players) and not _position_gaps(players):
        return []

    if team.league_id is None:
        return fill_national_roster_gaps(db, team, season, rng=rng)
    return fill_club_roster_gaps(db, team, season, rng=rng)
