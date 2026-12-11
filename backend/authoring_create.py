"""
FILE GUIDE — short create for nations and players (SIM-331)
==========================================================
What this file does:
    Creates a nation or a player from the compact authoring forms.
    A nation whose name matches a geography profile copies abbreviation,
    continent, region, population, and GDP the same way world seed does,
    then ensures the national-team shell exists. A player stores identity
    only (name, position, team, age). Skills stay on the skills editor.

Who calls it:
    POST /api/nations and POST /api/players.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import Nation, Player, Team
from backend.names_parser import NationProfile, get_name_generator
from backend.nation_quality import QUALITY_MAX, QUALITY_MIN, clamp_quality
from backend.nation_ratings import _get_or_create_rating
from backend.sim.career_curve import MAX_PLAYER_AGE, MIN_PLAYER_AGE
from backend.sim.free_agent_preferences import generate_preferences
from backend.sim.national_entries import get_or_create_national_team
from backend.updates import _clean_text

# Same positions the player directory offers.
PLAYER_CREATE_POSITIONS = frozenset(
    {"C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "RP", "CL"}
)


def geography_profile_for_name(name: str) -> NationProfile | None:
    """Return the geography profile whose name matches, ignoring case and extra space."""
    cleaned = (name or "").strip()
    if not cleaned:
        return None
    generator = get_name_generator()
    generator.ensure_loaded()
    exact = generator.nations.get(cleaned)
    if exact is not None:
        return exact
    folded = cleaned.casefold()
    for profile in generator.nations.values():
        if profile.name.casefold() == folded:
            return profile
    return None


def geography_profile_payload(name: str) -> dict:
    """Fields the create form uses to fill abbreviation when a profile matches."""
    from backend.nation_gdp import resolve_gdp_per_capita

    profile = geography_profile_for_name(name)
    if profile is None:
        return {"matched": False}
    return {
        "matched": True,
        "name": profile.name,
        "abbreviation": profile.abbreviation,
        "continent": profile.continent,
        "region": profile.region_code,
        "population": profile.population,
        "gdp_per_capita": resolve_gdp_per_capita(
            abbreviation=profile.abbreviation,
            continent=profile.continent,
        ),
    }


def _parse_baseball_quality(payload: dict) -> int:
    raw = payload.get("baseball_quality", 0)
    if raw in (None, ""):
        raw = 0
    try:
        quality = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Baseball quality must be an integer between {QUALITY_MIN} and {QUALITY_MAX}.",
        ) from exc
    if quality < QUALITY_MIN or quality > QUALITY_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"Baseball quality must be between {QUALITY_MIN} and {QUALITY_MAX}.",
        )
    return clamp_quality(quality)


def create_nation_from_payload(db: Session, payload: dict) -> Nation:
    """Insert a nation, apply geography defaults on a name match, and create its national team."""
    raw_name = _clean_text(payload.get("name"))
    if not raw_name:
        raise HTTPException(status_code=400, detail="Nation name is required.")
    if len(raw_name) > 120:
        raise HTTPException(status_code=400, detail="Nation name must be 120 characters or fewer.")

    profile = geography_profile_for_name(raw_name)
    canonical = profile.name if profile is not None else raw_name
    existing_names = db.scalars(select(Nation.name)).all()
    if any(existing.casefold() == canonical.casefold() for existing in existing_names):
        raise HTTPException(status_code=409, detail="A nation with that name already exists.")

    quality = _parse_baseball_quality(payload)
    submitted_abbr = _clean_text(payload.get("abbreviation"))
    if submitted_abbr and len(submitted_abbr) > 12:
        raise HTTPException(status_code=400, detail="Abbreviation must be 12 characters or fewer.")

    if profile is not None:
        # Same row mapping seed uses; the form's baseball quality replaces the seed's 0.
        from backend.seed import _nation_from_profile

        nation = _nation_from_profile(get_name_generator(), profile)
        nation.baseball_quality = quality
        nation.abbreviation = profile.abbreviation
    else:
        if not submitted_abbr:
            raise HTTPException(
                status_code=400,
                detail="Abbreviation is required when the name does not match a geography profile.",
            )
        nation = Nation(
            name=canonical,
            abbreviation=submitted_abbr.upper(),
            baseball_quality=quality,
            ai_update_bq=True,
            bq_score=0.0,
            population=0,
            gdp_per_capita=0,
        )

    db.add(nation)
    try:
        db.flush()
        _get_or_create_rating(db, nation.id)
        get_or_create_national_team(db, nation)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="A nation with that name already exists.") from exc
    db.refresh(nation)
    return nation


def _parse_player_age(payload: dict) -> int:
    raw = payload.get("age")
    try:
        age = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Age must be an integer between {MIN_PLAYER_AGE} and {MAX_PLAYER_AGE}.",
        ) from exc
    if age < MIN_PLAYER_AGE or age > MAX_PLAYER_AGE:
        raise HTTPException(
            status_code=400,
            detail=f"Age must be between {MIN_PLAYER_AGE} and {MAX_PLAYER_AGE}.",
        )
    return age


def _parse_player_team_id(db: Session, payload: dict) -> int | None:
    raw = payload.get("team_id")
    if raw in (None, ""):
        return None
    try:
        team_id = int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Team not found.") from exc
    if db.get(Team, team_id) is None:
        raise HTTPException(status_code=400, detail="Team not found.")
    return team_id


def create_player_from_payload(db: Session, payload: dict) -> Player:
    """Insert identity only. Bats/throws default R/R. No skills row."""
    name = _clean_text(payload.get("name"))
    if not name:
        raise HTTPException(status_code=400, detail="Player name is required.")
    if len(name) > 120:
        raise HTTPException(status_code=400, detail="Player name must be 120 characters or fewer.")

    position = (_clean_text(payload.get("position")) or "").upper()
    if position not in PLAYER_CREATE_POSITIONS:
        raise HTTPException(
            status_code=400,
            detail="Position must be one of C, 1B, 2B, 3B, SS, LF, CF, RF, DH, SP, RP, CL.",
        )

    age = _parse_player_age(payload)
    team_id = _parse_player_team_id(db, payload)
    player = Player(
        name=name,
        position=position,
        age=age,
        debut_age=age,
        peak_age=age,
        bats="R",
        throws="R",
        team_id=team_id,
        is_active=True,
        player_status="pro" if team_id is not None else "free_agent",
        fa_preferences=generate_preferences().to_dict(),
    )
    db.add(player)
    db.commit()
    db.refresh(player)
    return player
