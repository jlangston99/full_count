from __future__ import annotations

"""
FILE GUIDE — team ↔ ballpark binding and tenure history
=======================================================
What this file does:
    Binds clubs to a home ballpark, records tenure ranges for relocation, and
    serializes park pages (factors, dimensions, tenants).

Who calls it:
    Seed/repair, parks API, team updates (city change), and SIM-241 relocation.

Key concepts:
    - Park factor 100 = league average; above 100 favors hitters for that outcome.
    - Relocation closes the open history row and opens a new one; old parks remain.
"""

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.ballpark import get_ballpark
from backend.models import Ballpark, Team, TeamBallparkHistory, TeamBallparkSlot
from backend.park_adjustment import altitude_index
from backend.team_location import MULTI_CITY_SEPARATOR, parse_home_cities, team_city_label, team_home_cities
from backend.team_records import resolve_season
from backend.team_scope import is_national_team

HOME_VENUE_OWN = "own"
HOME_VENUE_OPPONENT = "opponent"
HOME_VENUE_NEUTRAL = "neutral"
HOME_VENUE_POLICIES = {HOME_VENUE_OWN, HOME_VENUE_OPPONENT, HOME_VENUE_NEUTRAL}

PARK_FACTOR_DOCS = (
    "Park factors are indexed to 100 as league average. Values above 100 increase "
    "that outcome (HR, doubles, triples, singles, or contact) for batters at this "
    "venue; values below 100 suppress it. Left/right (LHB/RHB) splits apply when "
    "the batter's handedness is known. Fence distances add a mild pull-side "
    "geometry modifier in the sim. Altitude is an extra factor on top of those "
    "numbers: 100 is sea level, home runs take the full bump, doubles and triples "
    "take 55% of it, and singles and contact take 35%. Weather and time of day "
    "are not factors. Capacity is listed for atmosphere only — games do not "
    "simulate sellouts."
)

NEUTRAL_PARK_FACTORS = {
    "hr": 100,
    "double": 100,
    "triple": 100,
    "single": 100,
    "contact": 100,
    "hr_lhb": 100,
    "hr_rhb": 100,
    "double_lhb": 100,
    "double_rhb": 100,
    "triple_lhb": 100,
    "triple_rhb": 100,
    "single_lhb": 100,
    "single_rhb": 100,
    "contact_lhb": 100,
    "contact_rhb": 100,
}

NEUTRAL_FENCE_DISTANCES_FT = {
    "lf_pole": 330,
    "lf": 330,
    "lcf_gap": 375,
    "cf": 400,
    "rcf_gap": 375,
    "rf": 330,
    "rf_pole": 330,
}


def average_ballpark_summary() -> dict:
    """Neutral 100 park card when a club has no bound ballpark."""
    return {
        "id": None,
        "name": "League average park",
        "city": None,
        "country": None,
        "park_factors": {
            "hr": 100,
            "double": 100,
            "triple": 100,
            "single": 100,
            "contact": 100,
            "hr_lhb": 100,
            "hr_rhb": 100,
        },
        "factor_docs": PARK_FACTOR_DOCS,
        "altitude_ft": 0,
        "altitude_factor": 100,
        "capacity": None,
        "logo_path": None,
        "is_average": True,
    }


def average_ballpark_detail_payload() -> dict:
    """Full park-page shaped payload for unbound clubs (all factors 100)."""
    return {
        "id": None,
        "name": "League average park",
        "city": None,
        "country": None,
        "park_factors": dict(NEUTRAL_PARK_FACTORS),
        "fence_distances_ft": dict(NEUTRAL_FENCE_DISTANCES_FT),
        "factor_docs": PARK_FACTOR_DOCS,
        "altitude_ft": 0,
        "altitude_factor": 100,
        "capacity": None,
        "logo_path": None,
        "tenants": [],
        "is_average": True,
    }



def normalize_home_venue_policy(value: object, *, default: str = HOME_VENUE_OWN) -> str:
    """Return own, opponent, or neutral. Blank uses default."""
    if value is None or str(value).strip() == "":
        return default
    policy = str(value).strip().lower()
    if policy not in HOME_VENUE_POLICIES:
        raise HTTPException(
            status_code=400,
            detail="home_venue_policy must be own, opponent, or neutral.",
        )
    return policy


def cities_from_payload(payload: dict) -> list[str]:
    """Home cities from a cities list, or a single / slash-joined city string."""
    raw = payload.get("cities")
    if isinstance(raw, list):
        cities = []
        for item in raw:
            text = str(item).strip() if item is not None else ""
            if text:
                cities.append(text)
        if cities:
            return cities
    city = payload.get("city")
    if city is None:
        return []
    label = str(city).strip()
    if not label:
        return []
    parts = parse_home_cities(label)
    return parts or [label]


def assign_team_ballparks(
    db: Session,
    team: Team,
    parks: list[Ballpark],
    *,
    season: int | None = None,
    restamp: bool = True,
) -> bool:
    """
    Replace a club's home parks. Order is the home-game rotation.

    Every park in the list stays a current tenant. Parks that drop out close
    their tenure and remain in history. The first park is team.ballpark_id.
    """
    effective_season = season if season is not None else resolve_season(db)
    unique: list[Ballpark] = []
    seen: set[int] = set()
    for park in parks:
        if park is None or park.id in seen:
            continue
        seen.add(park.id)
        unique.append(park)

    from backend.ballpark_rotation import team_ballpark_slots

    old_ids = [park.id for park in team_ballpark_slots(db, team.id)]
    new_ids = [park.id for park in unique]
    changed = old_ids != new_ids or team.ballpark_id != (new_ids[0] if new_ids else None)

    if old_ids != new_ids:
        _discard_unflushed_slots(db, team)
        persisted = list(
            db.scalars(select(TeamBallparkSlot).where(TeamBallparkSlot.team_id == team.id)).all()
        )
        for slot in persisted:
            db.delete(slot)
        loaded = team.__dict__.get("ballpark_slots")
        if loaded is not None:
            loaded.clear()
        db.flush()
        for order, park in enumerate(unique):
            db.add(
                TeamBallparkSlot(
                    team_id=team.id,
                    ballpark_id=park.id,
                    slot_order=order,
                )
            )
        db.flush()

    pending_open = [
        obj
        for obj in db.new
        if isinstance(obj, TeamBallparkHistory) and obj.team_id == team.id and obj.end_season is None
    ]
    open_rows = list(
        db.scalars(
            select(TeamBallparkHistory).where(
                and_(
                    TeamBallparkHistory.team_id == team.id,
                    TeamBallparkHistory.end_season.is_(None),
                )
            )
        ).all()
    ) + pending_open
    open_ids = {row.ballpark_id for row in open_rows}
    desired = set(new_ids)
    for row in open_rows:
        if row.ballpark_id not in desired:
            row.end_season = max(row.start_season, effective_season - 1)
            changed = True
    for park in unique:
        if park.id not in open_ids:
            db.add(
                TeamBallparkHistory(
                    team_id=team.id,
                    ballpark_id=park.id,
                    start_season=effective_season,
                    end_season=None,
                )
            )
            changed = True

    team.ballpark_id = unique[0].id if unique else None
    if (
        restamp
        and old_ids != new_ids
        and not (len(old_ids) == 0 and len(new_ids) <= 1)
    ):
        _restamp_scheduled_home_venues(db, team)
    return changed


def _discard_unflushed_slots(db: Session, team: Team) -> None:
    """Remove slot inserts from this transaction so a second assign cannot reuse slot_order."""
    pending = [
        obj
        for obj in list(db.new)
        if isinstance(obj, TeamBallparkSlot) and obj.team_id == team.id
    ]
    loaded = team.__dict__.get("ballpark_slots")
    for obj in pending:
        if loaded is not None and obj in loaded:
            loaded.remove(obj)
        db.expunge(obj)


def _replace_ballpark_slots(db: Session, team: Team, parks: list[Ballpark], *, season: int) -> None:
    """Point a club at these parks. Two or more rotate; one is the sole home; none unbinds."""
    assign_team_ballparks(db, team, parks, season=season)


def _restamp_scheduled_home_venues(db: Session, team: Team) -> None:
    """Rewrite unplayed league home sites after the park rotation changes."""
    from backend.game_venue import stamp_game_venue
    from backend.models import Game

    games = db.scalars(
        select(Game)
        .where(
            Game.home_team_id == team.id,
            Game.status == "scheduled",
            Game.tournament_id.is_(None),
        )
        .order_by(Game.date, Game.id)
    ).all()
    for game in games:
        stamp_game_venue(db, game, home_team=team)


def apply_explicit_ballpark_ids(
    db: Session,
    team: Team,
    ballpark_ids: list,
    *,
    season: int | None = None,
) -> None:
    """Save the team editor's park list and make sure each park's city is a home city."""
    parks = parks_from_ids(db, ballpark_ids)
    if (getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN) == HOME_VENUE_OWN:
        cities = team_home_cities(team)
        if not cities:
            label = (team.city or "").strip()
            cities = [label] if label else []
        for park in parks:
            if park.city and park.city not in cities:
                cities.append(park.city)
        if len(cities) >= 2:
            team.city = MULTI_CITY_SEPARATOR.join(cities)
        elif len(cities) == 1:
            team.city = cities[0]
    assign_team_ballparks(db, team, parks, season=season)


def parks_from_ids(db: Session, ballpark_ids: list) -> list[Ballpark]:
    """Load parks in the given order. Unknown ids are an error."""
    parks: list[Ballpark] = []
    seen: set[int] = set()
    for raw in ballpark_ids:
        try:
            park_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Ballpark ids must be integers.") from exc
        if park_id in seen:
            continue
        seen.add(park_id)
        park = db.get(Ballpark, park_id)
        if park is None:
            raise HTTPException(status_code=400, detail=f"Ballpark {park_id} not found.")
        parks.append(park)
    return parks


def generated_ballpark_name(city: str, team: Team | None = None) -> str:
    """Default stadium name when a city has no park yet ({city} {nick} Park)."""
    nick = (getattr(team, "nick_name", None) or "").strip() if team is not None else ""
    city_clean = (city or "").strip()
    if nick:
        return f"{city_clean} {nick} Park"
    return f"{city_clean} Park"


def find_city_ballpark(db: Session, city: str | None, country: str | None) -> Ballpark | None:
    """Exact city/country park, then a case-insensitive match so we do not duplicate."""
    park = get_ballpark(db, city, country)
    if park is not None:
        return park
    city_clean = (city or "").strip()
    country_clean = (country or "").strip()
    if not city_clean or not country_clean:
        return None
    return db.scalar(
        select(Ballpark).where(
            and_(
                func.lower(Ballpark.city) == city_clean.casefold(),
                func.lower(Ballpark.country) == country_clean.casefold(),
            )
        )
    )


def ensure_city_ballpark(
    db: Session,
    city: str | None,
    country: str | None,
    *,
    team: Team | None = None,
) -> Ballpark | None:
    """
    Bind-or-create a park for one home city.

    Existing parks stay put. A new city gets a generated stadium (seed name/factors
    when that city is in the catalog, otherwise a neutral {city} Park).
    """
    city_clean = (city or "").strip()
    country_clean = (country or "").strip()
    if not city_clean or not country_clean:
        return None
    existing = find_city_ballpark(db, city_clean, country_clean)
    if existing is not None:
        return existing

    from backend.ballpark_authoring import city_default_payload, create_ballpark_from_payload

    defaults = city_default_payload(db, city_clean, country_clean)
    name = defaults.get("suggested_name") or generated_ballpark_name(city_clean, team)
    return create_ballpark_from_payload(
        db,
        {
            "name": name,
            "city": city_clean,
            "country": country_clean,
            "altitude_ft": defaults.get("altitude_ft") or 0,
            "park_factors": defaults.get("park_factors"),
            "fence_distances_ft": defaults.get("fence_distances_ft"),
            "authoring_mode": "factors",
        },
    )


def configure_team_home_venues(
    db: Session,
    team: Team,
    *,
    policy: str,
    cities: list[str] | None = None,
    season: int | None = None,
    bind_parks: bool = True,
) -> str:
    """
    Set where a club plays when it is the home team.

    own — one or more cities (slash-joined), rotating parks when several exist.
    opponent — no home city; games use the away club's stadium.
    neutral — no home city; games use a neutral site even for the home team.
    """
    resolved = normalize_home_venue_policy(policy)
    effective_season = season if season is not None else resolve_season(db)
    team.home_venue_policy = resolved
    if resolved != HOME_VENUE_OWN:
        team.city = None
        if bind_parks:
            _replace_ballpark_slots(db, team, [], season=effective_season)
        return resolved

    cleaned = [city.strip() for city in (cities or []) if city and city.strip()]
    if not cleaned:
        raise HTTPException(
            status_code=400,
            detail="Own-park clubs need at least one city. Use opponent or neutral for no home city.",
        )
    team.city = cleaned[0] if len(cleaned) == 1 else MULTI_CITY_SEPARATOR.join(cleaned)
    if not bind_parks:
        return resolved
    parks: list[Ballpark] = []
    seen: set[int] = set()
    for city in cleaned:
        park = ensure_city_ballpark(db, city, team.country, team=team)
        if park is not None and park.id not in seen:
            parks.append(park)
            seen.add(park.id)
    _replace_ballpark_slots(db, team, parks, season=effective_season)
    return resolved


def lookup_ballparks_for_team(db: Session, team: Team) -> list[Ballpark]:
    """Parks for every home city, in city order. One city yields at most one park."""
    if (getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN) != HOME_VENUE_OWN:
        return []
    if is_national_team(team):
        city = team_city_label(team)
        park = get_ballpark(db, city, team.country) if city else None
        return [park] if park is not None else []

    cities = team_home_cities(team)
    if not cities:
        label = team_city_label(team)
        cities = [label] if label else []
    parks: list[Ballpark] = []
    seen: set[int] = set()
    for city in cities:
        park = get_ballpark(db, city, team.country)
        if park is not None and park.id not in seen:
            parks.append(park)
            seen.add(park.id)
    return parks


def lookup_ballpark_for_team(db: Session, team: Team) -> Ballpark | None:
    """Find the best ballpark row for a team's current city/country."""
    parks = lookup_ballparks_for_team(db, team)
    return parks[0] if parks else None


def current_ballpark_history(
    db: Session,
    team_id: int,
) -> TeamBallparkHistory | None:
    """Return the open (no end_season) tenure row for a team, if any."""
    return db.scalar(
        select(TeamBallparkHistory)
        .where(
            and_(
                TeamBallparkHistory.team_id == team_id,
                TeamBallparkHistory.end_season.is_(None),
            )
        )
        .order_by(TeamBallparkHistory.start_season.desc())
    )


def bind_team_ballpark(
    db: Session,
    team: Team,
    ballpark: Ballpark | None,
    *,
    season: int | None = None,
    force_history: bool = False,
) -> bool:
    """
    Set team.ballpark_id and maintain tenure history.

    Returns True when the binding or history changed.
    When ballpark is unchanged and an open history row exists, does nothing
    unless force_history is True (seed backfill of missing history).
    """
    effective_season = season if season is not None else resolve_season(db)
    new_id = ballpark.id if ballpark is not None else None
    changed = False

    if team.ballpark_id != new_id:
        open_row = current_ballpark_history(db, team.id)
        if open_row is not None and open_row.ballpark_id != new_id:
            # Close prior tenure at the season before the move takes effect.
            open_row.end_season = max(open_row.start_season, effective_season - 1)
            changed = True
        team.ballpark_id = new_id
        changed = True
        if new_id is not None:
            db.add(
                TeamBallparkHistory(
                    team_id=team.id,
                    ballpark_id=new_id,
                    start_season=effective_season,
                    end_season=None,
                )
            )
        return True

    if new_id is not None and (force_history or current_ballpark_history(db, team.id) is None):
        if current_ballpark_history(db, team.id) is None:
            db.add(
                TeamBallparkHistory(
                    team_id=team.id,
                    ballpark_id=new_id,
                    start_season=effective_season,
                    end_season=None,
                )
            )
            changed = True
    return changed


def relocate_team_ballpark(
    db: Session,
    team: Team,
    *,
    season: int | None = None,
    ballpark: Ballpark | None = None,
) -> Ballpark | None:
    """
    Relocate hook for SIM-241: rebind park from city or an explicit ballpark.

    A multi-city club keeps every matching stadium. An explicit ballpark replaces
    the rotation with that one park. Old parks stay in history.
    """
    effective_season = season if season is not None else resolve_season(db)
    if ballpark is not None:
        parks = [ballpark]
    else:
        parks = lookup_ballparks_for_team(db, team)
    assign_team_ballparks(db, team, parks, season=effective_season)
    return parks[0] if parks else None


def bind_club_team_ballparks(db: Session, *, season: int | None = None) -> int:
    """Bind every club team missing a park (or history) from city/country lookup."""
    from backend.ballpark_rotation import team_ballpark_slots

    effective_season = season if season is not None else resolve_season(db)
    updated = 0
    teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    for team in teams:
        if is_national_team(team):
            continue
        if (getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN) != HOME_VENUE_OWN:
            continue
        city_parks = lookup_ballparks_for_team(db, team)
        slot_ids = [park.id for park in team_ballpark_slots(db, team.id)]
        # A multi-city club with only the first stadium still plays in one city.
        if len(city_parks) >= 2 and len(slot_ids) < 2:
            if assign_team_ballparks(db, team, city_parks, season=effective_season):
                updated += 1
            continue
        if team.ballpark_id is not None and current_ballpark_history(db, team.id) is not None:
            continue
        park = (
            db.get(Ballpark, team.ballpark_id)
            if team.ballpark_id is not None
            else (city_parks[0] if city_parks else None)
        )
        if park is None:
            continue
        if bind_team_ballpark(db, team, park, season=effective_season, force_history=True):
            updated += 1
    return updated


def park_factors_dict(ballpark: Ballpark) -> dict[str, int]:
    """Serialize overall + LHB/RHB park factors for API responses."""
    return {
        "hr": ballpark.hr_factor,
        "double": ballpark.double_factor,
        "triple": ballpark.triple_factor,
        "single": ballpark.single_factor,
        "contact": ballpark.contact_factor,
        "hr_lhb": ballpark.hr_factor_lhb,
        "hr_rhb": ballpark.hr_factor_rhb,
        "double_lhb": ballpark.double_factor_lhb,
        "double_rhb": ballpark.double_factor_rhb,
        "triple_lhb": ballpark.triple_factor_lhb,
        "triple_rhb": ballpark.triple_factor_rhb,
        "single_lhb": ballpark.single_factor_lhb,
        "single_rhb": ballpark.single_factor_rhb,
        "contact_lhb": ballpark.contact_factor_lhb,
        "contact_rhb": ballpark.contact_factor_rhb,
    }


def fence_distances_dict(ballpark: Ballpark) -> dict[str, int]:
    """Serialize outfield fence distances in feet."""
    return {
        "lf_pole": ballpark.lf_pole_ft,
        "lf": ballpark.lf_ft,
        "lcf_gap": ballpark.lcf_gap_ft,
        "cf": ballpark.cf_ft,
        "rcf_gap": ballpark.rcf_gap_ft,
        "rf": ballpark.rf_ft,
        "rf_pole": ballpark.rf_pole_ft,
    }


def ballpark_summary(ballpark: Ballpark | None) -> dict:
    """Compact park card for team pages; unbound clubs get neutral 100 factors."""
    if ballpark is None:
        return average_ballpark_summary()
    return {
        "id": ballpark.id,
        "name": ballpark.name,
        "city": ballpark.city,
        "country": ballpark.country,
        "park_factors": {
            "hr": ballpark.hr_factor,
            "double": ballpark.double_factor,
            "triple": ballpark.triple_factor,
            "single": ballpark.single_factor,
            "contact": ballpark.contact_factor,
            "hr_lhb": ballpark.hr_factor_lhb,
            "hr_rhb": ballpark.hr_factor_rhb,
        },
        "factor_docs": PARK_FACTOR_DOCS,
        "altitude_ft": ballpark.altitude_ft or 0,
        "altitude_factor": altitude_index(ballpark.altitude_ft),
        "capacity": ballpark.capacity,
        "logo_path": ballpark.logo_path,
        "is_average": False,
    }


def _tenure_label(start_season: int, end_season: int | None) -> str:
    if end_season is None:
        return f"{start_season}–present"
    if end_season == start_season:
        return str(start_season)
    return f"{start_season}–{end_season}"


def ballpark_detail_payload(db: Session, ballpark: Ballpark) -> dict:
    """Full park page payload: factors, dimensions, docs, and tenant history."""
    history_rows = db.scalars(
        select(TeamBallparkHistory)
        .where(TeamBallparkHistory.ballpark_id == ballpark.id)
        .order_by(
            TeamBallparkHistory.end_season.is_not(None),
            TeamBallparkHistory.start_season.desc(),
        )
    ).all()
    team_ids = {row.team_id for row in history_rows}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    tenants: list[dict] = []
    for row in history_rows:
        team = teams.get(row.team_id)
        if team is None:
            continue
        tenants.append(
            {
                "id": team.id,
                "team_id": team.id,
                "team_name": team.name,
                "name": team.name,
                "nick_name": team.nick_name,
                "abbreviation": team.abbreviation,
                "display_name": f"{team.name} {team.nick_name or ''}".strip(),
                "is_national": is_national_team(team),
                "logo_path": team.logo_path,
                "color_primary": team.color_primary,
                "color_secondary": team.color_secondary,
                "start_season": row.start_season,
                "end_season": row.end_season,
                "tenure": _tenure_label(row.start_season, row.end_season),
                "is_current": row.end_season is None,
            }
        )

    return {
        "id": ballpark.id,
        "name": ballpark.name,
        "city": ballpark.city,
        "country": ballpark.country,
        "park_factors": park_factors_dict(ballpark),
        "fence_distances_ft": fence_distances_dict(ballpark),
        "factor_docs": PARK_FACTOR_DOCS,
        "altitude_ft": ballpark.altitude_ft or 0,
        "altitude_factor": altitude_index(ballpark.altitude_ft),
        "capacity": ballpark.capacity,
        "logo_path": ballpark.logo_path,
        "tenants": tenants,
    }
