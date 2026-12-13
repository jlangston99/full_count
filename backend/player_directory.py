"""
Player List directory query (SIM-553).

Reads the Player table, including people with no current-season stats.
Name search splits the stored ``name`` string: first token is the first
name, the rest is the last name.
"""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from backend.models import HallOfFameInductee, League, Nation, Player, PlayerSeasonStats, RetiredNumber, Team
from backend.nt_switch import load_nt_appearances
from backend.serializers import player_payload, season_stats_payload, team_card_payload
from backend.team_records import resolve_season
from backend.serializers import _national_team_id_by_name

DIRECTORY_PAGE_SIZE = 250


def split_player_name(name: str | None) -> tuple[str, str]:
    """First whitespace token is the first name; the rest is the last name."""
    parts = [part for part in str(name or "").strip().split() if part]
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


def name_matches_query(name: str | None, query: str | None) -> bool:
    """Case-insensitive first, last, or full-name match."""
    needle = str(query or "").strip().lower()
    if not needle:
        return True
    full = str(name or "").strip().lower()
    if " " in needle:
        return needle in full
    first, last = split_player_name(name)
    return needle in first.lower() or needle in last.lower()


def _like_pattern(needle: str) -> str:
    escaped = (
        needle.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
        .lower()
    )
    return f"%{escaped}%"


def _contains(column, needle: str):
    return func.lower(column).like(_like_pattern(needle), escape="\\")


def _name_clause(query: str):
    needle = query.strip()
    if " " in needle:
        return _contains(Player.name, needle)
    first = func.substr(Player.name, 1, func.instr(Player.name + " ", " ") - 1)
    last = func.substr(Player.name, func.instr(Player.name, " ") + 1)
    has_space = func.instr(Player.name, " ") > 0
    return or_(
        _contains(first, needle),
        and_(has_space, _contains(last, needle)),
    )


@lru_cache(maxsize=128)
def _cities_matching_region(needle: str) -> tuple[str, ...]:
    """Club cities whose geography region name or abbreviation matches."""
    from backend.team_location import _place_index

    token = needle.strip().lower()
    if not token:
        return ()
    cities: set[str] = set()
    for (_nation, city), entry in _place_index()["city_region"].items():
        abbr = entry[0] if entry else None
        name = entry[1] if entry and len(entry) > 1 else None
        haystack = f"{abbr or ''} {name or ''}".lower()
        if token in haystack and city:
            cities.add(city)
    return tuple(sorted(cities))


def _roster_clause():
    """Club roster pros. National-team duty leaves ``team_id`` on the club."""
    return and_(
        Player.team_id.is_not(None),
        Player.player_status == "pro",
        Player.is_active.is_(True),
    )


def _retired_clause():
    return or_(
        Player.player_status == "retired",
        and_(Player.is_active.is_(False), Player.player_status.notin_(("amateur", "free_agent"))),
    )


def resolve_directory_pool(
    *,
    all_players: bool,
    on_roster: bool,
    retired: bool,
) -> str:
    if all_players:
        return "all"
    if on_roster and retired:
        return "union"
    if on_roster:
        return "roster"
    if retired:
        return "retired"
    return "free_agent"


def _pool_clause(pool: str):
    if pool == "all":
        return None
    if pool == "roster":
        return _roster_clause()
    if pool == "retired":
        return _retired_clause()
    if pool == "union":
        return or_(_roster_clause(), _retired_clause())
    return Player.player_status == "free_agent"


def _location_clause(needle: str, primary_nation, secondary_nation):
    clauses = [
        _contains(Player.birth_city, needle),
        _contains(Player.birth_state, needle),
        _contains(func.coalesce(Player.birth_city, "") + ", " + func.coalesce(Player.birth_state, ""), needle),
        _contains(Team.city, needle),
        _contains(Team.country, needle),
        _contains(primary_nation.name, needle),
        _contains(secondary_nation.name, needle),
        _contains(primary_nation.abbreviation, needle),
        _contains(secondary_nation.abbreviation, needle),
    ]
    region_cities = _cities_matching_region(needle)
    if region_cities:
        clauses.append(Team.city.in_(region_cities))
        clauses.append(func.lower(Team.city).in_([city.lower() for city in region_cities]))
    return or_(*clauses)


def _nation_clause(nation_id: int | None, nation_id_b: int | None):
    ids = [value for value in (nation_id, nation_id_b) if value is not None]
    if len(ids) == 2:
        first, second = ids
        return or_(
            and_(Player.nation_id == first, Player.secondary_nation_id == second),
            and_(Player.nation_id == second, Player.secondary_nation_id == first),
        )
    if len(ids) == 1:
        chosen = ids[0]
        return or_(Player.nation_id == chosen, Player.secondary_nation_id == chosen)
    return None


def _apply_filters(
    query,
    *,
    pool: str,
    q: str | None,
    location: str | None,
    nation_id: int | None,
    nation_id_b: int | None,
    position: str | None,
    min_age: int | None,
    max_age: int | None,
    hof: str | None,
    retired_number: str | None,
    primary_nation,
    secondary_nation,
):
    pool_clause = _pool_clause(pool)
    if pool_clause is not None:
        query = query.where(pool_clause)
    if q and q.strip():
        query = query.where(_name_clause(q))
    if location and location.strip():
        query = query.where(_location_clause(location.strip(), primary_nation, secondary_nation))
    nation_clause = _nation_clause(nation_id, nation_id_b)
    if nation_clause is not None:
        query = query.where(nation_clause)
    if position:
        query = query.where(Player.position == position.strip().upper())
    if min_age is not None:
        query = query.where(Player.age >= int(min_age))
    if max_age is not None:
        query = query.where(Player.age <= int(max_age))
    if hof == "yes":
        query = query.where(exists(select(HallOfFameInductee.id).where(HallOfFameInductee.player_id == Player.id)))
    elif hof == "no":
        query = query.where(~exists(select(HallOfFameInductee.id).where(HallOfFameInductee.player_id == Player.id)))
    if retired_number == "yes":
        query = query.where(exists(select(RetiredNumber.id).where(RetiredNumber.player_id == Player.id)))
    elif retired_number == "no":
        query = query.where(~exists(select(RetiredNumber.id).where(RetiredNumber.player_id == Player.id)))
    return query


def list_player_directory(
    db: Session,
    *,
    season: int | None = None,
    all_players: bool = False,
    on_roster: bool = True,
    retired: bool = False,
    q: str | None = None,
    location: str | None = None,
    nation_id: int | None = None,
    nation_id_b: int | None = None,
    position: str | None = None,
    min_age: int | None = None,
    max_age: int | None = None,
    hof: str | None = None,
    retired_number: str | None = None,
    limit: int | None = DIRECTORY_PAGE_SIZE,
    offset: int = 0,
) -> dict:
    """Return matching directory rows plus the full match count."""
    resolved_season = resolve_season(db, season)
    pool = resolve_directory_pool(all_players=all_players, on_roster=on_roster, retired=retired)
    primary_nation = aliased(Nation)
    secondary_nation = aliased(Nation)

    count_query = (
        select(func.count(Player.id))
        .select_from(Player)
        .outerjoin(Team, Team.id == Player.team_id)
        .outerjoin(primary_nation, primary_nation.id == Player.nation_id)
        .outerjoin(secondary_nation, secondary_nation.id == Player.secondary_nation_id)
    )
    count_query = _apply_filters(
        count_query,
        pool=pool,
        q=q,
        location=location,
        nation_id=nation_id,
        nation_id_b=nation_id_b,
        position=position,
        min_age=min_age,
        max_age=max_age,
        hof=hof,
        retired_number=retired_number,
        primary_nation=primary_nation,
        secondary_nation=secondary_nation,
    )
    total = int(db.scalar(count_query) or 0)

    stats_join = and_(
        PlayerSeasonStats.player_id == Player.id,
        PlayerSeasonStats.season == resolved_season,
    )
    row_query = (
        select(Player, Team, PlayerSeasonStats)
        .outerjoin(Team, Team.id == Player.team_id)
        .outerjoin(PlayerSeasonStats, stats_join)
        .outerjoin(primary_nation, primary_nation.id == Player.nation_id)
        .outerjoin(secondary_nation, secondary_nation.id == Player.secondary_nation_id)
    )
    row_query = _apply_filters(
        row_query,
        pool=pool,
        q=q,
        location=location,
        nation_id=nation_id,
        nation_id_b=nation_id_b,
        position=position,
        min_age=min_age,
        max_age=max_age,
        hof=hof,
        retired_number=retired_number,
        primary_nation=primary_nation,
        secondary_nation=secondary_nation,
    )
    if pool == "roster":
        row_query = row_query.order_by(
            PlayerSeasonStats.ops_plus.desc().nullslast(),
            Player.name,
            Player.id,
        )
    else:
        row_query = row_query.order_by(Player.name, Player.id)

    start = max(0, int(offset or 0))
    if limit is not None:
        row_query = row_query.offset(start).limit(max(0, int(limit)))
    elif start:
        row_query = row_query.offset(start)

    rows = db.execute(row_query).all()
    league_ids = {team.league_id for _, team, _ in rows if team is not None and team.league_id is not None}
    leagues = {
        row.id: row
        for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    nation_ids: set[int] = set()
    for player, _, _ in rows:
        if player.nation_id is not None:
            nation_ids.add(player.nation_id)
        secondary_id = getattr(player, "secondary_nation_id", None)
        if secondary_id is not None:
            nation_ids.add(secondary_id)
    nations = {
        row.id: row
        for row in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    } if nation_ids else {}
    national_team_ids = _national_team_id_by_name(db)
    from backend.models import CurrentSeasonState
    from backend.nt_switch import get_nt_switch_policy

    mode, param = get_nt_switch_policy(db)
    state = db.get(CurrentSeasonState, 1)
    nt_context = {
        "season": state.season if state is not None else resolved_season,
        "lock_enabled": mode == "season",
        "nt_mode": mode,
        "nt_param": param,
    }
    nt_appearances = load_nt_appearances(db, [player.id for player, _, _ in rows])

    payload_rows = []
    for player, team, stats in rows:
        nation = nations.get(player.nation_id) if player.nation_id else None
        secondary = nations.get(player.secondary_nation_id) if getattr(player, "secondary_nation_id", None) else None
        row = {
            **player_payload(
                player,
                team,
                nation,
                secondary,
                national_team_ids=national_team_ids,
                nt_appearances=nt_appearances.get(player.id, []),
                **nt_context,
            ),
            "season_stats": season_stats_payload(stats) if stats is not None else None,
        }
        if team:
            team_league = leagues.get(team.league_id) if team.league_id else None
            team_data = team_card_payload(team, team_league)
            row.update(
                {
                    "abbreviation": team_data["abbreviation"],
                    "city": team_data["city"],
                    "country": team_data["country"],
                    "location_label": team_data["location_label"],
                    "city_geography_match": team_data["city_geography_match"],
                    "region_abbreviation": team_data.get("region_abbreviation"),
                    "region_name": team_data.get("region_name"),
                    "country_abbreviation": team_data.get("country_abbreviation"),
                    "league_id": team.league_id,
                    "league_name": team_league.name if team_league else None,
                    "league_abbreviation": team_league.abbreviation if team_league else None,
                    "logo_path": team_data["logo_path"],
                    "logo_paths": team_data["logo_paths"],
                    "color_primary": team_data["color_primary"],
                    "color_secondary": team_data["color_secondary"],
                }
            )
        else:
            row.update({"league_id": None, "league_name": None, "league_abbreviation": None})
        payload_rows.append(row)

    return {
        "season": resolved_season,
        "pool": pool,
        "total": total,
        "offset": start,
        "limit": None if limit is None else int(limit),
        "players": payload_rows,
    }
