from __future__ import annotations

"""
FILE GUIDE — Franchise expansion / relocation / realignment (SIM-241)
=====================================================================
What this file does:
    Commissioner-authored map changes: add clubs, move cities/parks, reshuffle
    divisions. Franchise identity is the stable Team.id; past TeamSeasonHistory
    rows are never rewritten.

Who calls it:
    Commissioner franchise-events API; POST /api/teams (offseason, no mid-season
    bypass); optional hooks from team PATCH relocation.
"""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, object_session

from backend.league_edit_guards import is_offseason, require_offseason
from backend.logo_utils import resolve_logo_path
from backend.models import (
    Ballpark,
    CurrentSeasonState,
    FranchiseEvent,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSubLeague,
    Team,
    TeamSeasonHistory,
)
from backend.roster_fill import fill_club_roster_gaps
from backend.team_ballpark import (
    HOME_VENUE_OWN,
    assign_team_ballparks,
    cities_from_payload,
    configure_team_home_venues,
    normalize_home_venue_policy,
    relocate_team_ballpark,
)
from backend.team_records import resolve_season
from backend.team_scope import is_national_team


EVENT_EXPANSION = "expansion"
EVENT_RELOCATION = "relocation"
EVENT_REALIGNMENT = "realignment"
VALID_EVENT_TYPES = {EVENT_EXPANSION, EVENT_RELOCATION, EVENT_REALIGNMENT}
EVENT_TYPE_META = {
    EVENT_EXPANSION: {
        "label": "Expansion",
        "blurb": "New club added to the league",
    },
    EVENT_RELOCATION: {
        "label": "Relocation",
        "blurb": "City, identity, or home park changed",
    },
    EVENT_REALIGNMENT: {
        "label": "Realignment",
        "blurb": "Moved to another division",
    },
}

MID_SEASON_DETAIL = (
    "Franchise map changes (expansion, relocation, realignment) should run in "
    "offseason. Pass acknowledge_mid_season=true to proceed with a warning — "
    "schedules and standings may need a later rebuild."
)

ADD_TEAM_OFFSEASON_DETAIL = (
    "Teams can only be added during the offseason. "
    "Advance into offseason first. Mid-season add is not allowed."
)


def _clean_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _effective_season(db: Session, payload: dict[str, Any]) -> int:
    raw = payload.get("effective_season")
    if raw is None or raw == "":
        return resolve_season(db)
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="effective_season must be an integer.") from exc


def _guard_mid_season(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """Require offseason unless commissioner explicitly acknowledges mid-season risk."""
    if is_offseason(db):
        return {"mid_season": False, "warning": None}
    if payload.get("acknowledge_mid_season"):
        return {
            "mid_season": True,
            "warning": (
                "Applied mid-season. Prefer offseason for expansion/realignment so the "
                "next season schedule rebuilds cleanly."
            ),
        }
    raise HTTPException(status_code=400, detail=MID_SEASON_DETAIL)


def _club_label(block: dict[str, Any] | None, team: Team | None = None) -> str:
    block = block or {}
    name = block.get("name") or (team.name if team is not None else None)
    nick = block.get("nick_name") or (team.nick_name if team is not None else None)
    abbr = block.get("abbreviation") or (team.abbreviation if team is not None else None)
    full = " ".join(part for part in (name, nick) if part)
    if full and abbr:
        return f"{full} ({abbr})"
    return full or abbr or ""


def _place_label(city: str | None, country: str | None = None) -> str:
    city_clean = (city or "").strip()
    country_clean = (country or "").strip()
    if city_clean and country_clean and country_clean.casefold() not in city_clean.casefold():
        return f"{city_clean}, {country_clean}"
    return city_clean or country_clean


def _policy_home_line(policy: str | None) -> str | None:
    if policy == "opponent":
        return "Home games at opponent stadiums"
    if policy == "neutral":
        return "Home games at a neutral site"
    return None


def _lookup_name(db: Session | None, model: type, entity_id: int | None) -> str | None:
    if db is None or not entity_id:
        return None
    row = db.get(model, int(entity_id))
    return getattr(row, "name", None) if row is not None else None


def _division_label(db: Session | None, division_id: int | None, stored: str | None = None) -> str | None:
    if db is not None and division_id:
        division = db.get(LeagueDivision, int(division_id))
        if division is not None:
            if division.subleague_id:
                sub = db.get(LeagueSubLeague, division.subleague_id)
                if sub is not None and sub.name:
                    return f"{sub.name} · {division.name}"
            return division.name
    return stored


def _park_name(db: Session | None, park_id: int | None, stored: str | None = None) -> str | None:
    if stored:
        return stored
    return _lookup_name(db, Ballpark, park_id)


def _league_card(db: Session | None, league_id: int | None, stored_name: str | None = None) -> dict[str, Any] | None:
    if db is not None and league_id:
        league = db.get(League, int(league_id))
        if league is not None:
            from backend.serializers import league_payload

            return league_payload(league)
    if stored_name or league_id:
        return {"id": league_id, "name": stored_name, "abbreviation": None}
    return None


def _team_card(db: Session | None, event: FranchiseEvent, payload: dict[str, Any]) -> dict[str, Any] | None:
    team = None
    if db is not None and event.team_id:
        team = db.get(Team, event.team_id)
    if team is not None:
        from backend.serializers import team_payload

        return team_payload(team)
    identity = payload.get("after") if isinstance(payload.get("after"), dict) else payload
    label_src = identity if isinstance(identity, dict) else {}
    if not event.team_id and not label_src.get("name"):
        return None
    return {
        "id": event.team_id,
        "name": label_src.get("name") or payload.get("name"),
        "nick_name": label_src.get("nick_name") or payload.get("nick_name"),
        "abbreviation": label_src.get("abbreviation") or payload.get("abbreviation"),
        "city": label_src.get("city") or payload.get("city"),
        "country": label_src.get("country") or payload.get("country"),
    }


def _expansion_display(db: Session | None, payload: dict[str, Any]) -> dict[str, Any]:
    league_id = payload.get("league_id")
    league = _league_card(db, league_id, payload.get("league_name"))
    division = _division_label(db, payload.get("division_id"), payload.get("division_name"))
    park_name = _park_name(db, payload.get("ballpark_id"), payload.get("ballpark_name"))
    policy = payload.get("home_venue_policy")
    club = _club_label(payload)
    league_name = (league or {}).get("name") or payload.get("league_name")
    joined = " · ".join(part for part in (league_name, division) if part)
    summary = f"{club or 'New club'} joins {joined}" if joined else (club or "New expansion club")
    lines: list[str] = []
    home_policy = _policy_home_line(policy)
    if home_policy:
        lines.append(home_policy)
    else:
        place = _place_label(payload.get("city"), payload.get("country"))
        if park_name and place:
            lines.append(f"Home: {place} · {park_name}")
        elif park_name:
            lines.append(f"Park: {park_name}")
        elif place:
            lines.append(f"Home: {place}")
    roster_n = payload.get("roster_players_added")
    if isinstance(roster_n, int) and roster_n:
        lines.append(f"{roster_n} roster players added")
    if payload.get("schedule_regenerated"):
        lines.append("League schedule rebuilt")
    return {
        "league": league,
        "division_name": division,
        "ballpark_name": park_name,
        "summary": summary,
        "detail_lines": lines,
    }


def _relocation_display(db: Session | None, payload: dict[str, Any]) -> dict[str, Any]:
    before = payload.get("before") if isinstance(payload.get("before"), dict) else {}
    after = payload.get("after") if isinstance(payload.get("after"), dict) else {}
    before_place = _place_label(before.get("city"), before.get("country"))
    after_place = _place_label(after.get("city"), after.get("country"))
    before_club = _club_label(before)
    after_club = _club_label(after)
    before_park = _park_name(db, before.get("ballpark_id"), before.get("ballpark_name"))
    after_park = _park_name(db, after.get("ballpark_id"), after.get("ballpark_name"))
    after_policy = after.get("home_venue_policy")
    lines: list[str] = []
    summary = None
    policy_line = _policy_home_line(after_policy)
    if before_place and after_place and before_place != after_place:
        summary = f"{before_place} → {after_place}"
    elif after_place and after_place != before_place:
        summary = f"Moved to {after_place}"
    if before_club and after_club and before_club != after_club:
        rename = f"Renamed {before_club} → {after_club}"
        lines.append(rename)
        summary = summary or rename
    if policy_line:
        lines.append(policy_line)
        summary = summary or policy_line
    elif before_park and after_park and before_park != after_park:
        park_line = f"Park: {before_park} → {after_park}"
        lines.append(park_line)
        summary = summary or park_line
    elif after_park and after_park != before_park:
        park_line = f"Park: {after_park}"
        lines.append(park_line)
        summary = summary or park_line
    preserved = payload.get("history_rows_preserved")
    if isinstance(preserved, int) and preserved:
        lines.append(f"{preserved} prior season rows kept under this franchise")
    if not summary:
        summary = after_club or "Franchise relocated"
    return {
        "summary": summary,
        "detail_lines": lines,
        "ballpark_name": after_park,
    }


def _realignment_display(db: Session | None, payload: dict[str, Any]) -> dict[str, Any]:
    before = payload.get("before") if isinstance(payload.get("before"), dict) else {}
    after = payload.get("after") if isinstance(payload.get("after"), dict) else {}
    league_id = payload.get("league_id") or after.get("league_id") or before.get("league_id")
    league = _league_card(db, league_id, payload.get("league_name"))
    from_div = _division_label(db, before.get("division_id"), before.get("division_name"))
    to_div = _division_label(db, after.get("division_id"), after.get("division_name"))
    league_name = (league or {}).get("name")
    move = " → ".join(part for part in (from_div or "—", to_div or "—"))
    summary = f"{league_name}: {move}" if league_name else f"Division {move}"
    lines: list[str] = []
    if from_div or to_div:
        lines.append(f"Division {move}")
    return {
        "league": league,
        "from_division_name": from_div,
        "to_division_name": to_div,
        "summary": summary,
        "detail_lines": lines,
    }


def franchise_event_payload(event: FranchiseEvent) -> dict[str, Any]:
    """Serialize one franchise event for API / team profile."""
    payload = event.payload or {}
    db = object_session(event)
    meta = EVENT_TYPE_META.get(event.event_type, {"label": (event.event_type or "").replace("_", " ").title(), "blurb": ""})
    team = _team_card(db, event, payload)
    display: dict[str, Any] = {"summary": meta["label"], "detail_lines": []}
    if event.event_type == EVENT_EXPANSION:
        display = _expansion_display(db, payload)
    elif event.event_type == EVENT_RELOCATION:
        display = _relocation_display(db, payload)
    elif event.event_type == EVENT_REALIGNMENT:
        display = _realignment_display(db, payload)
    return {
        "id": event.id,
        "team_id": event.team_id,
        "event_type": event.event_type,
        "event_type_label": meta["label"],
        "event_type_blurb": meta["blurb"],
        "effective_season": event.effective_season,
        "payload": payload,
        "team": team,
        "league": display.get("league"),
        "summary": display.get("summary"),
        "detail_lines": display.get("detail_lines") or [],
        "division_name": display.get("division_name"),
        "from_division_name": display.get("from_division_name"),
        "to_division_name": display.get("to_division_name"),
        "ballpark_name": display.get("ballpark_name"),
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def list_franchise_events(
    db: Session,
    *,
    team_id: int | None = None,
    event_type: str | None = None,
    league_id: int | None = None,
    limit: int = 100,
) -> list[FranchiseEvent]:
    """Newest-first franchise event rows with optional filters."""
    query = select(FranchiseEvent)
    if team_id is not None:
        query = query.where(FranchiseEvent.team_id == team_id)
    if event_type:
        query = query.where(FranchiseEvent.event_type == event_type)
    # Fetch extra when filtering by league_id in payload (SQLite JSON path varies).
    fetch_limit = limit * 5 if league_id is not None else limit
    rows = list(
        db.scalars(
            query.order_by(FranchiseEvent.effective_season.desc(), FranchiseEvent.id.desc()).limit(
                fetch_limit
            )
        ).all()
    )
    if league_id is not None:
        rows = [
            row
            for row in rows
            if (row.payload or {}).get("league_id") == league_id
            or (row.payload or {}).get("before", {}).get("league_id") == league_id
            or (row.payload or {}).get("after", {}).get("league_id") == league_id
        ]
    return rows[:limit]


def events_for_team(db: Session, team_id: int) -> list[dict[str, Any]]:
    """Franchise timeline for the team history dashboard."""
    rows = db.scalars(
        select(FranchiseEvent)
        .where(FranchiseEvent.team_id == team_id)
        .order_by(FranchiseEvent.effective_season.desc(), FranchiseEvent.id.desc())
    ).all()
    return [franchise_event_payload(row) for row in rows]


def _record_event(
    db: Session,
    *,
    team_id: int | None,
    event_type: str,
    effective_season: int,
    payload: dict[str, Any],
) -> FranchiseEvent:
    row = FranchiseEvent(
        team_id=team_id,
        event_type=event_type,
        effective_season=effective_season,
        payload=payload,
    )
    db.add(row)
    db.flush()
    return row


def _regenerate_league_schedule(db: Session, league_id: int) -> bool:
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return False
    team_count = int(db.scalar(select(func.count(Team.id)).where(Team.league_id == league_id)) or 0)
    if team_count < 2:
        return False
    config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
    if config is None:
        return False
    from backend.sim.schedule import regenerate_league_schedule_for_season

    regenerate_league_schedule_for_season(db, league_id, int(state.season))
    return True


def _first_present(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key not in payload:
            continue
        value = payload.get(key)
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _optional_int(payload: dict[str, Any], *keys: str) -> int | None:
    raw = _first_present(payload, *keys)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{keys[0]} must be an integer.") from exc


def create_club_team(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Add one club during the offseason by reusing the expand_league insert.

    Refuses outside offseason even when acknowledge_mid_season is set. Country
    comes from the body, or from the league region when that region is one country.
    Logo, colors, park, and roster stay on the expansion path — not this payload.
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Team payload must be an object.")
    if not is_offseason(db):
        raise HTTPException(status_code=400, detail=ADD_TEAM_OFFSEASON_DETAIL)

    name = _clean_text(payload.get("name"))
    nick = _clean_text(_first_present(payload, "nick_name", "nick"))
    abbr = _clean_text(_first_present(payload, "abbreviation", "abbr"))
    city = _clean_text(payload.get("city"))
    league_id = _optional_int(payload, "league_id", "league")
    division_id = _optional_int(payload, "division_id", "division")
    missing = [
        label
        for label, value in (
            ("name", name),
            ("nick_name", nick),
            ("abbreviation", abbr),
            ("city", city),
            ("league_id", league_id),
            ("division_id", division_id),
        )
        if not value
    ]
    if missing:
        raise HTTPException(status_code=400, detail=f"Required: {', '.join(missing)}.")

    league = db.get(League, int(league_id))
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")

    country = _clean_text(payload.get("country"))
    if not country:
        from backend.region_data import default_country_for_league_region

        country = default_country_for_league_region(league.region, db)
    if not country:
        raise HTTPException(
            status_code=400,
            detail="country is required when the league region is not a single country.",
        )

    return expand_league(
        db,
        {
            "league_id": int(league_id),
            "division_id": int(division_id),
            "name": name,
            "nick_name": nick,
            "abbreviation": abbr,
            "country": country,
            "city": city,
            "generate_roster": True,
        },
    )


def expand_league(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Add a club to a league/division with a generated roster.

    Past standings are untouched. Schedule regenerates in offseason.
    """
    guard = _guard_mid_season(db, payload)
    season = _effective_season(db, payload)

    league_id = payload.get("league_id")
    if league_id is None:
        raise HTTPException(status_code=400, detail="league_id is required for expansion.")
    league = db.get(League, int(league_id))
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")

    division_id = payload.get("division_id")
    if division_id is None:
        raise HTTPException(status_code=400, detail="division_id is required for expansion.")
    division = db.get(LeagueDivision, int(division_id))
    if division is None or division.league_id != league.id:
        raise HTTPException(status_code=400, detail="Division not found in this league.")

    name = _clean_text(payload.get("name"))
    nick = _clean_text(payload.get("nick_name"))
    abbr = _clean_text(payload.get("abbreviation"))
    country = _clean_text(payload.get("country"))
    if not (name and nick and abbr and country):
        raise HTTPException(
            status_code=400,
            detail="Expansion needs name, nick_name, abbreviation, and country.",
        )
    policy = normalize_home_venue_policy(payload.get("home_venue_policy"))
    cities = cities_from_payload(payload)
    if policy == HOME_VENUE_OWN and not cities:
        cities = [name]
    city = cities[0] if policy == HOME_VENUE_OWN and len(cities) == 1 else (
        " / ".join(cities) if policy == HOME_VENUE_OWN else None
    )

    existing = db.scalar(
        select(Team).where(
            and_(Team.league_id == league.id, Team.abbreviation == abbr.upper())
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=400,
            detail=f"Abbreviation {abbr.upper()} is already used in this league.",
        )

    team_logo, team_primary, team_secondary = resolve_logo_path("teams", name, nick)
    team = Team(
        name=name,
        nick_name=nick,
        abbreviation=abbr.upper(),
        league_id=league.id,
        subleague_id=division.subleague_id,
        division_id=division.id,
        country=country,
        city=city,
        home_venue_policy=policy,
        debut_season=season,
        logo_path=_clean_text(payload.get("logo_path")) or team_logo,
        color_primary=_clean_text(payload.get("color_primary")) or team_primary,
        color_secondary=_clean_text(payload.get("color_secondary")) or team_secondary,
        wins=0,
        losses=0,
    )
    db.add(team)
    db.flush()

    configure_team_home_venues(
        db,
        team,
        policy=policy,
        cities=cities,
        season=season,
        bind_parks=not payload.get("ballpark_ids"),
    )
    if payload.get("ballpark_ids"):
        from backend.team_ballpark import apply_explicit_ballpark_ids

        apply_explicit_ballpark_ids(db, team, payload["ballpark_ids"], season=season)

    roster_added: list[str] = []
    if payload.get("generate_roster", True):
        roster_added = fill_club_roster_gaps(db, team, season)

    schedule_regenerated = False
    if is_offseason(db) or payload.get("regenerate_schedule"):
        if is_offseason(db) or payload.get("acknowledge_mid_season"):
            schedule_regenerated = _regenerate_league_schedule(db, league.id)

    park = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
    event = _record_event(
        db,
        team_id=team.id,
        event_type=EVENT_EXPANSION,
        effective_season=season,
        payload={
            "league_id": league.id,
            "league_name": league.name,
            "league_abbreviation": league.abbreviation,
            "division_id": division.id,
            "division_name": division.name,
            "subleague_id": division.subleague_id,
            "subleague_name": division.subleague.name if division.subleague else None,
            "name": team.name,
            "nick_name": team.nick_name,
            "abbreviation": team.abbreviation,
            "city": team.city,
            "cities": cities if policy == HOME_VENUE_OWN else [],
            "home_venue_policy": team.home_venue_policy,
            "country": team.country,
            "ballpark_id": team.ballpark_id,
            "ballpark_name": park.name if park is not None else None,
            "debut_season": season,
            "roster_players_added": len(roster_added),
            "schedule_regenerated": schedule_regenerated,
            **({"mid_season_warning": guard["warning"]} if guard["warning"] else {}),
        },
    )
    db.commit()
    db.refresh(team)
    db.refresh(event)

    return {
        "event": franchise_event_payload(event),
        "team_id": team.id,
        "franchise_id": team.id,
        "roster_added": roster_added,
        "schedule_regenerated": schedule_regenerated,
        "warning": guard["warning"],
    }


def relocate_franchise(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Change city/name/park while keeping Team.id (franchise identity) stable.

    Does not rewrite TeamSeasonHistory — prior seasons stay under the same team_id.
    """
    guard = _guard_mid_season(db, payload)
    season = _effective_season(db, payload)

    team_id = payload.get("team_id")
    if team_id is None:
        raise HTTPException(status_code=400, detail="team_id is required for relocation.")
    team = db.get(Team, int(team_id))
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    if is_national_team(team):
        raise HTTPException(status_code=400, detail="National teams cannot relocate.")

    from backend.ballpark_rotation import team_ballpark_slots

    before_slot_ids = [park.id for park in team_ballpark_slots(db, team.id)]
    before_park = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
    before = {
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "city": team.city,
        "country": team.country,
        "ballpark_id": team.ballpark_id,
        "ballpark_name": before_park.name if before_park is not None else None,
        "home_venue_policy": getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN,
    }

    if "name" in payload:
        name = _clean_text(payload.get("name"))
        if not name:
            raise HTTPException(status_code=400, detail="Team name is required.")
        team.name = name
    if "nick_name" in payload:
        nick = _clean_text(payload.get("nick_name"))
        if nick:
            team.nick_name = nick
    if "abbreviation" in payload:
        abbr = _clean_text(payload.get("abbreviation"))
        if not abbr:
            raise HTTPException(status_code=400, detail="Abbreviation is required.")
        if team.league_id is not None:
            clash = db.scalar(
                select(Team).where(
                    and_(
                        Team.league_id == team.league_id,
                        Team.abbreviation == abbr.upper(),
                        Team.id != team.id,
                    )
                )
            )
            if clash is not None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Abbreviation {abbr.upper()} is already used in this league.",
                )
        team.abbreviation = abbr.upper()
    if "country" in payload:
        country = _clean_text(payload.get("country"))
        if country:
            team.country = country

    venues_configured = False
    if (
        "home_venue_policy" in payload
        or "cities" in payload
        or "city" in payload
    ):
        policy = normalize_home_venue_policy(
            payload.get("home_venue_policy"),
            default=getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN,
        )
        cities = cities_from_payload(payload)
        if policy == HOME_VENUE_OWN and not cities:
            raise HTTPException(
                status_code=400,
                detail="Own-park clubs need at least one city. Use opponent or neutral for no home city.",
            )
        explicit_parks = bool(payload.get("ballpark_ids")) or "ballpark_id" in payload
        configure_team_home_venues(
            db,
            team,
            policy=policy,
            cities=cities,
            season=season,
            bind_parks=not explicit_parks,
        )
        venues_configured = True

    explicit_park = None
    if payload.get("ballpark_ids"):
        from backend.team_ballpark import apply_explicit_ballpark_ids

        apply_explicit_ballpark_ids(db, team, payload["ballpark_ids"], season=season)
        explicit_park = True
    elif "ballpark_id" in payload:
        ballpark_id = payload.get("ballpark_id")
        if ballpark_id is None:
            assign_team_ballparks(db, team, [], season=season)
        else:
            park = db.get(Ballpark, int(ballpark_id))
            if park is None:
                raise HTTPException(status_code=400, detail="Ballpark not found.")
            explicit_park = park
            assign_team_ballparks(db, team, [park], season=season)
    elif not venues_configured:
        relocate_team_ballpark(db, team, season=season)

    after_park = db.get(Ballpark, team.ballpark_id) if team.ballpark_id else None
    after = {
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "city": team.city,
        "country": team.country,
        "ballpark_id": team.ballpark_id,
        "ballpark_name": after_park.name if after_park is not None else None,
        "home_venue_policy": getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN,
    }
    after_slot_ids = [park.id for park in team_ballpark_slots(db, team.id)]
    if before == after and before_slot_ids == after_slot_ids and explicit_park is None:
        raise HTTPException(status_code=400, detail="No relocation changes provided.")

    # Confirm archived history still keyed by this franchise id.
    history_count = int(
        db.scalar(select(func.count(TeamSeasonHistory.id)).where(TeamSeasonHistory.team_id == team.id)) or 0
    )

    event = _record_event(
        db,
        team_id=team.id,
        event_type=EVENT_RELOCATION,
        effective_season=season,
        payload={
            "before": before,
            "after": after,
            "history_rows_preserved": history_count,
            **({"mid_season_warning": guard["warning"]} if guard["warning"] else {}),
        },
    )
    db.commit()
    db.refresh(team)
    db.refresh(event)

    return {
        "event": franchise_event_payload(event),
        "team_id": team.id,
        "franchise_id": team.id,
        "history_rows_preserved": history_count,
        "warning": guard["warning"],
    }


def realign_teams(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """
    Move clubs between divisions for the next season without rewriting history.

    Each TeamSeasonHistory row keeps its archived division_id for that season.
    """
    guard = _guard_mid_season(db, payload)
    # Structure moves mirror Edit League: hard offseason unless acknowledged.
    if not guard["mid_season"]:
        require_offseason(db, detail=MID_SEASON_DETAIL)
    season = _effective_season(db, payload)

    moves = payload.get("moves")
    if not isinstance(moves, list) or not moves:
        # Single-team shorthand
        if payload.get("team_id") is not None and payload.get("division_id") is not None:
            moves = [{"team_id": payload["team_id"], "division_id": payload["division_id"]}]
        else:
            raise HTTPException(
                status_code=400,
                detail="realignment needs moves: [{team_id, division_id}, ...] or team_id + division_id.",
            )

    events: list[FranchiseEvent] = []
    applied: list[dict[str, Any]] = []
    league_ids: set[int] = set()

    for move in moves:
        if not isinstance(move, dict):
            raise HTTPException(status_code=400, detail="Each move must be an object.")
        team = db.get(Team, int(move["team_id"]))
        if team is None:
            raise HTTPException(status_code=404, detail=f"Team {move.get('team_id')} not found.")
        if is_national_team(team) or team.league_id is None:
            raise HTTPException(status_code=400, detail=f"Team {team.id} is not a club in a league.")

        division = db.get(LeagueDivision, int(move["division_id"]))
        if division is None or division.league_id != team.league_id:
            raise HTTPException(
                status_code=400,
                detail=f"Division {move.get('division_id')} is not in team {team.id}'s league.",
            )

        before_div = db.get(LeagueDivision, team.division_id) if team.division_id else None
        before = {
            "league_id": team.league_id,
            "division_id": team.division_id,
            "division_name": before_div.name if before_div is not None else None,
            "subleague_id": team.subleague_id,
        }
        if team.division_id == division.id:
            continue

        team.division_id = division.id
        team.subleague_id = division.subleague_id
        league_ids.add(team.league_id)

        after = {
            "league_id": team.league_id,
            "division_id": team.division_id,
            "division_name": division.name,
            "subleague_id": team.subleague_id,
        }
        event = _record_event(
            db,
            team_id=team.id,
            event_type=EVENT_REALIGNMENT,
            effective_season=season,
            payload={
                "before": before,
                "after": after,
                "league_id": team.league_id,
                "league_name": team.league.name if team.league else None,
                **({"mid_season_warning": guard["warning"]} if guard["warning"] else {}),
            },
        )
        events.append(event)
        applied.append({"team_id": team.id, "before": before, "after": after})

    if not applied:
        raise HTTPException(status_code=400, detail="No division changes to apply.")

    schedule_regenerated = False
    if is_offseason(db) or payload.get("regenerate_schedule"):
        for league_id in league_ids:
            if _regenerate_league_schedule(db, league_id):
                schedule_regenerated = True

    db.commit()
    for event in events:
        db.refresh(event)

    return {
        "events": [franchise_event_payload(event) for event in events],
        "moves": applied,
        "schedule_regenerated": schedule_regenerated,
        "warning": guard["warning"],
    }


def apply_franchise_event(db: Session, payload: dict[str, Any]) -> dict[str, Any]:
    """Dispatch POST /api/commissioner/franchise-events by event_type."""
    event_type = _clean_text(payload.get("event_type"))
    if event_type not in VALID_EVENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"event_type must be one of: {', '.join(sorted(VALID_EVENT_TYPES))}.",
        )
    if event_type == EVENT_EXPANSION:
        return expand_league(db, payload)
    if event_type == EVENT_RELOCATION:
        return relocate_franchise(db, payload)
    return realign_teams(db, payload)


def maybe_log_relocation_from_team_patch(
    db: Session,
    team: Team,
    *,
    before: dict[str, Any],
    season: int | None = None,
) -> FranchiseEvent | None:
    """
    When Entity Edit changes city/name/park, append a relocation audit row.

    Skips national teams and no-op identity changes.
    """
    if is_national_team(team):
        return None
    after = {
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "city": team.city,
        "country": team.country,
        "ballpark_id": team.ballpark_id,
        "home_venue_policy": getattr(team, "home_venue_policy", None) or HOME_VENUE_OWN,
    }
    identity_keys = ("name", "nick_name", "abbreviation", "city", "country", "ballpark_id", "home_venue_policy")
    if all(before.get(key) == after.get(key) for key in identity_keys):
        return None
    effective = season if season is not None else resolve_season(db)
    history_count = int(
        db.scalar(select(func.count(TeamSeasonHistory.id)).where(TeamSeasonHistory.team_id == team.id)) or 0
    )
    return _record_event(
        db,
        team_id=team.id,
        event_type=EVENT_RELOCATION,
        effective_season=effective,
        payload={
            "before": before,
            "after": after,
            "history_rows_preserved": history_count,
            "source": "team_patch",
        },
    )
