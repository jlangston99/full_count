from __future__ import annotations

"""
FILE GUIDE — commissioner ballpark create/edit
==============================================
What this file does:
    Creates and updates ballparks from commissioner payloads. Derives park factors
    from fence dimensions (and vice versa) for the two authoring modes.

Who calls it:
    parks router POST/PATCH and derive helper endpoints.
"""

from statistics import mean

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.ballpark_seed_data import BALLPARK_SEEDS
from backend.models import Ballpark, Team, TeamBallparkSlot, Tournament, TournamentBallparkSlot
from backend.park_adjustment import altitude_index
from backend.team_ballpark import (
    NEUTRAL_FENCE_DISTANCES_FT,
    NEUTRAL_PARK_FACTORS,
    fence_distances_dict,
    park_factors_dict,
)

# Known city elevations for optional "fill from city" defaults. Unknown cities stay at sea level.
CITY_ALTITUDE_FT = {
    "addis ababa": 7726,
    "bogota": 8660,
    "bogotá": 8660,
    "calgary": 3428,
    "colorado springs": 6035,
    "cusco": 11152,
    "denver": 5280,
    "johannesburg": 5751,
    "kathmandu": 4593,
    "la paz": 11975,
    "lhasa": 12000,
    "mexico city": 7349,
    "nairobi": 5889,
    "quito": 9350,
    "salt lake city": 4226,
    "ulaanbaatar": 4430,
}

FACTOR_KEYS = ("hr", "double", "triple", "single", "contact")
FENCE_KEYS = ("lf_pole", "lf", "lcf_gap", "cf", "rcf_gap", "rf", "rf_pole")
FENCE_HEIGHT_KEYS = tuple(f"{key}_height" for key in FENCE_KEYS)

DEFAULT_FENCE_DISTANCES = {
    "lf_pole": 330,
    "lf": 330,
    "lcf_gap": 375,
    "cf": 400,
    "rcf_gap": 375,
    "rf": 330,
    "rf_pole": 330,
}

DEFAULT_FENCE_HEIGHTS = dict.fromkeys(FENCE_KEYS, 8)


def _clamp(value: float, low: int = 70, high: int = 150) -> int:
    return int(max(low, min(high, round(value))))


def _optional_int(value: object | None, *, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Numeric ballpark fields must be integers.") from exc


def _clean_text(value: object | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _factor_payload(raw: dict | None) -> dict[str, int]:
    payload = raw or {}
    result: dict[str, int] = {}
    for key in FACTOR_KEYS:
        value = _optional_int(payload.get(key), default=100)
        result[key] = _clamp(float(value or 100))
    for side in ("lhb", "rhb"):
        for key in FACTOR_KEYS:
            field = f"{key}_{side}"
            overall = result[key]
            value = _optional_int(payload.get(field), default=overall)
            result[field] = _clamp(float(value or overall))
    return result


def _fence_payload(raw: dict | None) -> dict[str, int]:
    payload = raw or {}
    result = dict(DEFAULT_FENCE_DISTANCES)
    for key in FENCE_KEYS:
        value = _optional_int(payload.get(key), default=result[key])
        if value is not None:
            result[key] = max(250, min(500, value))
    return result


def _fence_height_payload(raw: dict | None) -> dict[str, int]:
    payload = raw or {}
    result = dict(DEFAULT_FENCE_HEIGHTS)
    for key in FENCE_KEYS:
        value = _optional_int(payload.get(f"{key}_height"), default=result[key])
        if value is not None:
            result[key] = max(3, min(40, value))
    return result


def derive_factors_from_dimensions(
    fences: dict | None,
    *,
    fence_heights: dict | None = None,
) -> dict[str, int]:
    """Estimate park factors from outfield distances and optional fence heights."""
    distances = _fence_payload(fences)
    heights = _fence_height_payload(fence_heights)
    avg_distance = mean(distances.values())
    cf = distances["cf"]
    gap_avg = mean((distances["lcf_gap"], distances["rcf_gap"]))
    lf_pull = mean((distances["lf_pole"], distances["lf"], distances["lcf_gap"]))
    rf_pull = mean((distances["rf_pole"], distances["rf"], distances["rcf_gap"]))
    avg_height = mean(heights.values())

    hr = _clamp(100 + (400 - cf) * 0.55 + (8 - avg_height) * 1.5)
    triple = _clamp(100 + (avg_distance - 360) * 0.35)
    double = _clamp(100 + (gap_avg - 375) * 0.25)
    single = _clamp(100 - (avg_distance - 360) * 0.12)
    contact = _clamp(100 - (avg_distance - 360) * 0.08 + (avg_height - 8) * 0.5)

    # LHB pulls toward RF; RHB pulls toward LF.
    hr_lhb = _clamp(hr + (330 - rf_pull) * 0.35)
    hr_rhb = _clamp(hr + (330 - lf_pull) * 0.35)
    double_lhb = _clamp(double + (375 - rf_pull) * 0.15)
    double_rhb = _clamp(double + (375 - lf_pull) * 0.15)
    triple_lhb = _clamp(triple + (distances["rcf_gap"] - 375) * 0.1)
    triple_rhb = _clamp(triple + (distances["lcf_gap"] - 375) * 0.1)
    single_lhb = _clamp(single + (rf_pull - 330) * 0.05)
    single_rhb = _clamp(single + (lf_pull - 330) * 0.05)
    contact_lhb = _clamp(contact + (heights["rf"] - 8) * 0.4)
    contact_rhb = _clamp(contact + (heights["lf"] - 8) * 0.4)

    return {
        "hr": hr,
        "double": double,
        "triple": triple,
        "single": single,
        "contact": contact,
        "hr_lhb": hr_lhb,
        "hr_rhb": hr_rhb,
        "double_lhb": double_lhb,
        "double_rhb": double_rhb,
        "triple_lhb": triple_lhb,
        "triple_rhb": triple_rhb,
        "single_lhb": single_lhb,
        "single_rhb": single_rhb,
        "contact_lhb": contact_lhb,
        "contact_rhb": contact_rhb,
    }


def derive_dimensions_from_factors(factors: dict | None) -> dict[str, int]:
    """Suggest fence distances that match authored park factors."""
    values = _factor_payload(factors)
    hr = values["hr"]
    triple = values["triple"]
    double = values["double"]
    gap = _clamp(375 + (double - 100) * 1.2, low=320, high=430)
    cf = _clamp(400 - (hr - 100) * 1.8, low=300, high=450)
    corner = _clamp(330 - (hr - 100) * 0.8, low=280, high=360)
    stretch = _clamp(corner + (triple - 100) * 0.6, low=corner, high=420)
    return {
        "lf_pole": corner,
        "lf": corner,
        "lcf_gap": gap,
        "cf": cf,
        "rcf_gap": gap,
        "rf": stretch,
        "rf_pole": corner,
    }


def _apply_factors_to_ballpark(ballpark: Ballpark, factors: dict[str, int]) -> None:
    ballpark.hr_factor = factors["hr"]
    ballpark.double_factor = factors["double"]
    ballpark.triple_factor = factors["triple"]
    ballpark.single_factor = factors["single"]
    ballpark.contact_factor = factors["contact"]
    ballpark.hr_factor_lhb = factors["hr_lhb"]
    ballpark.hr_factor_rhb = factors["hr_rhb"]
    ballpark.double_factor_lhb = factors["double_lhb"]
    ballpark.double_factor_rhb = factors["double_rhb"]
    ballpark.triple_factor_lhb = factors["triple_lhb"]
    ballpark.triple_factor_rhb = factors["triple_rhb"]
    ballpark.single_factor_lhb = factors["single_lhb"]
    ballpark.single_factor_rhb = factors["single_rhb"]
    ballpark.contact_factor_lhb = factors["contact_lhb"]
    ballpark.contact_factor_rhb = factors["contact_rhb"]


def _apply_fences_to_ballpark(ballpark: Ballpark, fences: dict[str, int]) -> None:
    ballpark.lf_pole_ft = fences["lf_pole"]
    ballpark.lf_ft = fences["lf"]
    ballpark.lcf_gap_ft = fences["lcf_gap"]
    ballpark.cf_ft = fences["cf"]
    ballpark.rcf_gap_ft = fences["rcf_gap"]
    ballpark.rf_ft = fences["rf"]
    ballpark.rf_pole_ft = fences["rf_pole"]


def _resolve_authoring_values(payload: dict) -> tuple[dict[str, int], dict[str, int]]:
    mode = (payload.get("authoring_mode") or "factors").strip().lower()
    if mode not in {"factors", "dimensions"}:
        raise HTTPException(status_code=400, detail="authoring_mode must be 'factors' or 'dimensions'.")

    if mode == "dimensions":
        fences = _fence_payload(payload.get("fence_distances_ft"))
        factors = derive_factors_from_dimensions(
            fences,
            fence_heights=payload.get("fence_heights_ft"),
        )
        return factors, fences

    factors = _factor_payload(payload.get("park_factors"))
    fences = derive_dimensions_from_factors(factors)
    if payload.get("fence_distances_ft"):
        fences = _fence_payload(payload.get("fence_distances_ft"))
    return factors, fences


def _validate_identity(payload: dict) -> tuple[str, str, str]:
    name = _clean_text(payload.get("name"))
    city = _clean_text(payload.get("city"))
    country = _clean_text(payload.get("country"))
    if not name:
        raise HTTPException(status_code=400, detail="Ballpark name is required.")
    if not city:
        raise HTTPException(status_code=400, detail="City is required.")
    if not country:
        raise HTTPException(status_code=400, detail="Country is required.")
    return name, city, country


def _ensure_unique_city_country(
    db: Session,
    city: str,
    country: str,
    *,
    exclude_id: int | None = None,
) -> None:
    existing = db.scalar(
        select(Ballpark).where(Ballpark.city == city, Ballpark.country == country)
    )
    if existing is not None and existing.id != exclude_id:
        raise HTTPException(
            status_code=400,
            detail=f"A ballpark already exists for {city}, {country}.",
        )


def _sync_team_slots(db: Session, ballpark: Ballpark, team_ids: list[int] | None) -> None:
    """Add or drop this park on each club. Other home parks stay in the rotation."""
    if team_ids is None:
        return
    from backend.ballpark_rotation import team_ballpark_slots
    from backend.team_ballpark import assign_team_ballparks
    from backend.team_records import resolve_season

    existing_team_ids = {
        row.team_id
        for row in db.scalars(
            select(TeamBallparkSlot).where(TeamBallparkSlot.ballpark_id == ballpark.id)
        ).all()
    }
    desired: list[int] = []
    seen: set[int] = set()
    for raw in team_ids:
        team_id = int(raw)
        if team_id in seen:
            continue
        seen.add(team_id)
        desired.append(team_id)
    season = resolve_season(db)

    for team_id in existing_team_ids - set(desired):
        team = db.get(Team, team_id)
        if team is None:
            continue
        remaining = [park for park in team_ballpark_slots(db, team.id) if park.id != ballpark.id]
        assign_team_ballparks(db, team, remaining, season=season)

    for team_id in desired:
        team = db.get(Team, team_id)
        if team is None:
            raise HTTPException(status_code=400, detail=f"Team {team_id} not found.")
        current = list(team_ballpark_slots(db, team.id))
        if any(park.id == ballpark.id for park in current):
            continue
        # No slots yet: keep the current primary, then this park, so both stay active.
        if not current and team.ballpark_id and team.ballpark_id != ballpark.id:
            primary = db.get(Ballpark, team.ballpark_id)
            if primary is not None:
                current = [primary]
        assign_team_ballparks(db, team, [*current, ballpark], season=season)
        _append_home_city(team, ballpark.city)


def _append_home_city(team: Team, city: str | None) -> None:
    """Add a park's city when the club does not already list two home cities."""
    if not city:
        return
    from backend.team_location import parse_home_cities

    label = (team.city or "").strip()
    parts = parse_home_cities(label)
    if not parts and label:
        parts = [label]
    if city in parts or len(parts) >= 2:
        return
    parts.append(city)
    team.city = parts[0] if len(parts) == 1 else " / ".join(parts)


def _sync_tournament_slots(db: Session, ballpark: Ballpark, tournament_ids: list[int] | None) -> None:
    if tournament_ids is None:
        return
    db.execute(delete(TournamentBallparkSlot).where(TournamentBallparkSlot.ballpark_id == ballpark.id))
    seen: set[int] = set()
    for order, tournament_id in enumerate(tournament_ids):
        if tournament_id in seen:
            continue
        seen.add(tournament_id)
        tournament = db.get(Tournament, tournament_id)
        if tournament is None:
            raise HTTPException(status_code=400, detail=f"Tournament {tournament_id} not found.")
        db.add(
            TournamentBallparkSlot(
                tournament_id=tournament_id,
                ballpark_id=ballpark.id,
                slot_order=order,
            )
        )
        if tournament.host_ballpark_id is None and order == 0:
            tournament.host_ballpark_id = ballpark.id


def assignment_payload(db: Session, ballpark: Ballpark) -> dict:
    team_rows = db.scalars(
        select(TeamBallparkSlot)
        .where(TeamBallparkSlot.ballpark_id == ballpark.id)
        .order_by(TeamBallparkSlot.slot_order)
    ).all()
    tournament_rows = db.scalars(
        select(TournamentBallparkSlot)
        .where(TournamentBallparkSlot.ballpark_id == ballpark.id)
        .order_by(TournamentBallparkSlot.slot_order)
    ).all()
    team_ids = [row.team_id for row in team_rows]
    tournament_ids = [row.tournament_id for row in tournament_rows]
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    tournaments = {
        tournament.id: tournament
        for tournament in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()
    } if tournament_ids else {}
    return {
        "team_ids": team_ids,
        "tournament_ids": tournament_ids,
        "teams": [
            {
                "id": team_id,
                "name": teams[team_id].name,
                "abbreviation": teams[team_id].abbreviation,
            }
            for team_id in team_ids
            if team_id in teams
        ],
        "tournaments": [
            {
                "id": tournament_id,
                "name": tournaments[tournament_id].name,
                "abbreviation": tournaments[tournament_id].abbreviation,
            }
            for tournament_id in tournament_ids
            if tournament_id in tournaments
        ],
    }


def _altitude_ft(value: object | None, *, default: int = 0) -> int:
    parsed = _optional_int(value, default=default)
    return max(0, min(15000, parsed if parsed is not None else default))


def _capacity(value: object | None) -> int | None:
    if value is None or value == "":
        return None
    parsed = _optional_int(value)
    if parsed is None:
        return None
    return max(0, min(200000, parsed))


def _apply_presentation(ballpark: Ballpark, payload: dict, *, creating: bool) -> None:
    """Altitude feeds the engine. Capacity and logo are presentation only."""
    if creating or "altitude_ft" in payload:
        ballpark.altitude_ft = _altitude_ft(payload.get("altitude_ft"), default=getattr(ballpark, "altitude_ft", 0) or 0)
    if creating or "capacity" in payload:
        ballpark.capacity = _capacity(payload.get("capacity"))
    if creating or "logo_path" in payload:
        ballpark.logo_path = _clean_text(payload.get("logo_path"))


def _seed_for_city(city: str, country: str):
    city_key = city.casefold()
    country_key = country.casefold()
    for seed in BALLPARK_SEEDS:
        if seed.city.casefold() == city_key and seed.country.casefold() == country_key:
            return seed
    return None


def _seed_factor_dict(seed) -> dict[str, int]:
    def side(overall: int, split: int | None) -> int:
        return overall if split is None else split

    return {
        "hr": seed.hr_factor,
        "double": seed.double_factor,
        "triple": seed.triple_factor,
        "single": seed.single_factor,
        "contact": seed.contact_factor,
        "hr_lhb": side(seed.hr_factor, seed.hr_factor_lhb),
        "hr_rhb": side(seed.hr_factor, seed.hr_factor_rhb),
        "double_lhb": side(seed.double_factor, seed.double_factor_lhb),
        "double_rhb": side(seed.double_factor, seed.double_factor_rhb),
        "triple_lhb": side(seed.triple_factor, seed.triple_factor_lhb),
        "triple_rhb": side(seed.triple_factor, seed.triple_factor_rhb),
        "single_lhb": side(seed.single_factor, seed.single_factor_lhb),
        "single_rhb": side(seed.single_factor, seed.single_factor_rhb),
        "contact_lhb": side(seed.contact_factor, seed.contact_factor_lhb),
        "contact_rhb": side(seed.contact_factor, seed.contact_factor_rhb),
    }


def city_default_payload(db: Session, city: str, country: str) -> dict:
    """Optional generate-from-city defaults: seed factors when known, plus altitude."""
    city_clean = city.strip()
    country_clean = country.strip()
    if not city_clean or not country_clean:
        raise HTTPException(status_code=400, detail="City and country are required.")
    seed = _seed_for_city(city_clean, country_clean)
    existing = db.scalar(
        select(Ballpark).where(Ballpark.city == city_clean, Ballpark.country == country_clean)
    )
    fences = dict(NEUTRAL_FENCE_DISTANCES_FT)
    factors = dict(NEUTRAL_PARK_FACTORS)
    suggested_name = None
    if seed is not None:
        factors = _seed_factor_dict(seed)
        if seed.fences is not None:
            fences = {
                "lf_pole": seed.fences.lf_pole,
                "lf": seed.fences.lf,
                "lcf_gap": seed.fences.lcf_gap,
                "cf": seed.fences.cf,
                "rcf_gap": seed.fences.rcf_gap,
                "rf": seed.fences.rf,
                "rf_pole": seed.fences.rf_pole,
            }
        suggested_name = seed.name
    altitude_ft = CITY_ALTITUDE_FT.get(city_clean.casefold(), 0)
    return {
        "city": city_clean,
        "country": country_clean,
        "suggested_name": suggested_name,
        "altitude_ft": altitude_ft,
        "altitude_factor": altitude_index(altitude_ft),
        "capacity": None,
        "matched_seed": seed is not None,
        "existing_park_id": existing.id if existing is not None else None,
        "park_factors": factors,
        "fence_distances_ft": fences,
        "note": (
            "Altitude is an extra engine factor on top of the factor table. "
            "Seeded parks start at sea level so existing scoring stays put until you set elevation. "
            "Capacity is presentation only."
        ),
    }


def ballpark_edit_payload(db: Session, ballpark: Ballpark) -> dict:
    assignments = assignment_payload(db, ballpark)
    return {
        "id": ballpark.id,
        "name": ballpark.name,
        "city": ballpark.city,
        "country": ballpark.country,
        "altitude_ft": ballpark.altitude_ft or 0,
        "altitude_factor": altitude_index(ballpark.altitude_ft),
        "capacity": ballpark.capacity,
        "logo_path": ballpark.logo_path,
        "park_factors": park_factors_dict(ballpark),
        "fence_distances_ft": fence_distances_dict(ballpark),
        **assignments,
    }


def create_ballpark_from_payload(db: Session, payload: dict) -> Ballpark:
    name, city, country = _validate_identity(payload)
    _ensure_unique_city_country(db, city, country)
    factors, fences = _resolve_authoring_values(payload)
    ballpark = Ballpark(name=name, city=city, country=country)
    _apply_factors_to_ballpark(ballpark, factors)
    _apply_fences_to_ballpark(ballpark, fences)
    _apply_presentation(ballpark, payload, creating=True)
    db.add(ballpark)
    db.flush()
    _sync_team_slots(db, ballpark, payload.get("team_ids"))
    _sync_tournament_slots(db, ballpark, payload.get("tournament_ids"))
    return ballpark


def update_ballpark_from_payload(db: Session, ballpark: Ballpark, payload: dict) -> Ballpark:
    if "name" in payload:
        name = _clean_text(payload.get("name"))
        if not name:
            raise HTTPException(status_code=400, detail="Ballpark name is required.")
        ballpark.name = name
    city = ballpark.city
    country = ballpark.country
    if "city" in payload:
        city = _clean_text(payload.get("city")) or city
    if "country" in payload:
        country = _clean_text(payload.get("country")) or country
    if "city" in payload or "country" in payload:
        _ensure_unique_city_country(db, city, country, exclude_id=ballpark.id)
        ballpark.city = city
        ballpark.country = country

    if "authoring_mode" in payload or "park_factors" in payload or "fence_distances_ft" in payload:
        merged = {
            "authoring_mode": payload.get("authoring_mode", "factors"),
            "park_factors": payload.get("park_factors"),
            "fence_distances_ft": payload.get("fence_distances_ft"),
            "fence_heights_ft": payload.get("fence_heights_ft"),
        }
        factors, fences = _resolve_authoring_values(merged)
        _apply_factors_to_ballpark(ballpark, factors)
        _apply_fences_to_ballpark(ballpark, fences)
    elif "park_factors" in payload:
        _apply_factors_to_ballpark(ballpark, _factor_payload(payload.get("park_factors")))
    elif "fence_distances_ft" in payload:
        _apply_fences_to_ballpark(ballpark, _fence_payload(payload.get("fence_distances_ft")))

    _apply_presentation(ballpark, payload, creating=False)
    _sync_team_slots(db, ballpark, payload.get("team_ids"))
    _sync_tournament_slots(db, ballpark, payload.get("tournament_ids"))
    return ballpark
