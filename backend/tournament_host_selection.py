"""
FILE GUIDE — per-edition tournament host selection (SIM-243, SIM-287)
=====================================================================
What this file does:
    Resolves commissioner-authored host nation/ballpark for a tournament edition,
    stamps games by stage when a host row is tagged, and advances the next
    edition's hosts from the city pool when recurrence is Advance.

Who calls it:
    game_venue.stamp_game_venue, serializers.tournament_payload, tournament clone.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.ballpark_rotation import tournament_game_index
from backend.models import (
    Ballpark,
    Game,
    Nation,
    Team,
    Tournament,
    TournamentBallparkSlot,
    TournamentGame,
    TournamentStage,
)
from backend.tournament_hosts import HOME_BALLPARK_TOURNAMENT_ABBRS, TOURNAMENT_HOST_CONFIG

# Seeded World Cup / WBC editions default to Advance; others stay Clear.
ADVANCE_DEFAULT_ABBRS = frozenset({"WC", "WBC"})

HOST_PAYLOAD_KEYS = (
    "host_sites",
    "host_nation_ids",
    "host_ballpark_ids",
    "host_nation_id",
    "host_ballpark_id",
    "host_recurrence",
)


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def uses_home_ballparks(tournament: Tournament) -> bool:
    """True when this series always plays at club homes (no neutral host)."""
    abbr = (tournament.abbreviation or "").upper()
    return abbr in HOME_BALLPARK_TOURNAMENT_ABBRS


def default_host_recurrence(tournament: Tournament) -> str:
    """Clear empties the next edition. Advance fills it from the host pool."""
    if uses_home_ballparks(tournament):
        return "clear"
    abbr = (tournament.abbreviation or "").upper()
    if abbr in ADVANCE_DEFAULT_ABBRS:
        return "advance"
    return "clear"


def effective_host_recurrence(tournament: Tournament) -> str:
    stored = getattr(tournament, "host_recurrence", None)
    if stored in {"clear", "advance"}:
        return stored
    return default_host_recurrence(tournament)


def host_pool_for_tournament(tournament: Tournament) -> list[dict[str, str]]:
    """Suggested host cities from template pool (abbr config or edition host_cities)."""
    if uses_home_ballparks(tournament):
        return []
    if tournament.host_cities:
        return list(tournament.host_cities)
    abbr = (tournament.abbreviation or "").upper()
    config = TOURNAMENT_HOST_CONFIG.get(abbr) or {}
    return list(config.get("host_cities") or [])


def _is_untagged(site: dict[str, Any]) -> bool:
    return site.get("stage_number") is None and site.get("stage_scope") != "all"


def _normalize_site(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    nation_id = _optional_int(raw.get("nation_id") if "nation_id" in raw else raw.get("host_nation_id"))
    ballpark_id = _optional_int(
        raw.get("ballpark_id") if "ballpark_id" in raw else raw.get("host_ballpark_id")
    )
    if nation_id is None and ballpark_id is None:
        return None
    site: dict[str, Any] = {"nation_id": nation_id, "ballpark_id": ballpark_id}
    scope = str(raw.get("stage_scope") or "").strip().lower()
    stage_number = _optional_int(raw.get("stage_number"))
    if scope == "all":
        site["stage_scope"] = "all"
    elif stage_number is not None:
        site["stage_number"] = stage_number
        site["stage_scope"] = "stage"
    return site


def normalize_host_sites(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    sites: list[dict[str, Any]] = []
    for item in raw:
        site = _normalize_site(item)
        if site is not None:
            sites.append(site)
    return sites


def effective_host_sites(tournament: Tournament) -> list[dict[str, Any]]:
    """Ordered co-host sites for this edition (from JSON or legacy scalars)."""
    stored = getattr(tournament, "host_sites", None)
    if stored:
        sites = [_normalize_site(row) for row in stored]
        return [site for site in sites if site is not None]
    nation_id = getattr(tournament, "host_nation_id", None)
    ballpark_id = getattr(tournament, "host_ballpark_id", None)
    if nation_id is None and ballpark_id is None:
        return []
    return [{"nation_id": nation_id, "ballpark_id": ballpark_id}]


def _select_sites_for_stage(
    sites: list[dict[str, Any]],
    stage_number: int | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Pick the host rows that apply to this stage.

    Specific stage tags win. Otherwise rows marked all-stages. Otherwise
    untagged rows, which keep the SIM-243 per-game rotate.
    Returns (rows, matched_specific_stage).
    """
    if stage_number is not None:
        specific = [site for site in sites if site.get("stage_number") == stage_number]
        if specific:
            return specific, True
        all_stages = [site for site in sites if site.get("stage_scope") == "all"]
        if all_stages:
            return all_stages, False
    untagged = [site for site in sites if _is_untagged(site)]
    if untagged:
        return untagged, False
    if stage_number is None:
        all_stages = [site for site in sites if site.get("stage_scope") == "all"]
        if all_stages:
            return all_stages, False
    return [], False


def _stage_for_game(
    db: Session,
    game: Game,
    stage: TournamentStage | None,
) -> TournamentStage | None:
    if stage is not None:
        return stage
    if game.id is None:
        return None
    link = db.scalar(select(TournamentGame).where(TournamentGame.game_id == game.id))
    if link is None:
        return None
    return db.get(TournamentStage, link.stage_id)


def _stage_game_index(db: Session, game: Game, stage: TournamentStage) -> int:
    """How many games in this stage were stamped before this one."""
    if game.id is not None:
        linked_id = db.scalar(
            select(TournamentGame.id).where(
                TournamentGame.game_id == game.id,
                TournamentGame.stage_id == stage.id,
            )
        )
        if linked_id is not None:
            prior = db.scalar(
                select(func.count(TournamentGame.id)).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.id < linked_id,
                )
            )
            return int(prior or 0)
    prior = db.scalar(
        select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)
    )
    return int(prior or 0)


def sync_edition_host_sites(
    db: Session,
    tournament: Tournament,
    host_sites: list[dict[str, Any]] | None,
) -> None:
    """Persist ordered host sites and keep slots + slot-0 scalars in sync."""
    normalized: list[dict[str, Any]] = []
    if host_sites is not None:
        for raw in host_sites:
            site = _normalize_site(raw)
            if site is not None:
                normalized.append(site)

    tournament.host_sites = normalized or None

    first = normalized[0] if normalized else None
    tournament.host_nation_id = first["nation_id"] if first else None
    tournament.host_ballpark_id = first["ballpark_id"] if first else None

    db.execute(
        delete(TournamentBallparkSlot).where(
            TournamentBallparkSlot.tournament_id == tournament.id
        )
    )
    db.expire(tournament, ["ballpark_slots"])
    db.flush()
    seen_parks: set[int] = set()
    slot_order = 0
    for site in normalized:
        park_id = site.get("ballpark_id")
        if park_id is None or park_id in seen_parks:
            continue
        if db.get(Ballpark, park_id) is None:
            continue
        seen_parks.add(park_id)
        db.add(
            TournamentBallparkSlot(
                tournament_id=tournament.id,
                ballpark_id=park_id,
                slot_order=slot_order,
            )
        )
        slot_order += 1
    db.flush()


def _stamp_site(db: Session, game: Game, site: dict[str, Any]) -> bool:
    park_id = site.get("ballpark_id")
    if park_id:
        park = db.get(Ballpark, park_id)
        if park is not None:
            game.home_venue_city = park.city
            game.venue_country = park.country
            return True

    nation_id = site.get("nation_id")
    if nation_id:
        nation = db.get(Nation, nation_id)
        if nation is not None:
            game.home_venue_city = None
            game.venue_country = nation.name
            return True
    return False


def apply_edition_host_venue(
    db: Session,
    game: Game,
    tournament: Tournament,
    stage: TournamentStage | None = None,
) -> bool:
    """Stamp game venue from edition host site(s). Returns True if applied."""
    if uses_home_ballparks(tournament):
        return False
    sites = effective_host_sites(tournament)
    if not sites:
        return False

    resolved_stage = _stage_for_game(db, game, stage)
    stage_number = resolved_stage.stage_number if resolved_stage is not None else None
    chosen, specific_stage = _select_sites_for_stage(sites, stage_number)
    if not chosen:
        return False

    if specific_stage and resolved_stage is not None:
        index = _stage_game_index(db, game, resolved_stage) % len(chosen)
    else:
        index = tournament_game_index(db, game, tournament.id) % len(chosen)
    return _stamp_site(db, game, chosen[index])


def _site_label(db: Session, site: dict[str, Any]) -> str | None:
    park_id = site.get("ballpark_id")
    if park_id:
        park = db.get(Ballpark, park_id)
        if park is not None:
            return f"{park.name} ({park.city}, {park.country})"
    nation_id = site.get("nation_id")
    if nation_id:
        nation = db.get(Nation, nation_id)
        if nation is not None:
            return nation.name
    return None


def host_site_label(db: Session | None, tournament: Tournament) -> str | None:
    """Human-readable host site(s) for detail headers and schedule."""
    if db is None:
        return None
    labels = [_site_label(db, site) for site in effective_host_sites(tournament)]
    labels = [label for label in labels if label]
    if not labels:
        return None
    if len(labels) == 1:
        return labels[0]
    return "; ".join(labels)


def host_club_conflict_warning(db: Session, tournament: Tournament) -> str | None:
    """Non-blocking warning when any host park is an active club home stadium."""
    park_ids = {
        site["ballpark_id"]
        for site in effective_host_sites(tournament)
        if site.get("ballpark_id") is not None
    }
    if not park_ids:
        return None

    warnings: list[str] = []
    for park_id in sorted(park_ids):
        clubs = db.scalars(
            select(Team).where(
                Team.ballpark_id == park_id,
                Team.league_id.is_not(None),
            )
        ).all()
        if not clubs:
            continue
        names = ", ".join(sorted({team.name for team in clubs if team.name}))
        park = db.get(Ballpark, park_id)
        park_name = park.name if park else "A selected park"
        warnings.append(f"{park_name} is also the home stadium for {names}")

    if not warnings:
        return None
    suffix = " League and tournament calendars may overlap at these sites."
    if len(warnings) == 1:
        return warnings[0] + ". League and tournament calendars may overlap at this site."
    return " ".join(f"{part}." for part in warnings) + suffix


def _stage_name(tournament: Tournament, site: dict[str, Any]) -> str | None:
    if site.get("stage_scope") == "all":
        return "All stages"
    number = site.get("stage_number")
    if number is None:
        return None
    for stage in tournament.stages or []:
        if stage.stage_number == number:
            return stage.name
    return f"Stage {number}"


def _resolved_host_sites(db: Session, tournament: Tournament) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for site in effective_host_sites(tournament):
        nation = db.get(Nation, site["nation_id"]) if site.get("nation_id") else None
        park = db.get(Ballpark, site["ballpark_id"]) if site.get("ballpark_id") else None
        rows.append(
            {
                "nation_id": site.get("nation_id"),
                "nation_name": nation.name if nation else None,
                "ballpark_id": site.get("ballpark_id"),
                "ballpark_name": park.name if park else None,
                "ballpark_city": park.city if park else None,
                "ballpark_country": park.country if park else None,
                "stage_number": site.get("stage_number"),
                "stage_scope": site.get("stage_scope") or "untagged",
                "stage_name": _stage_name(tournament, site),
                "label": _site_label(db, site),
            }
        )
    return rows


def host_payload_fields(db: Session | None, tournament: Tournament) -> dict:
    """Serialize edition host fields for tournament API payloads."""
    sites = _resolved_host_sites(db, tournament) if db is not None else []
    first = sites[0] if sites else None
    conflict = host_club_conflict_warning(db, tournament) if db is not None else None
    return {
        "host_cities": tournament.host_cities,
        "host_city_rotation": tournament.host_city_rotation,
        "host_sites": sites,
        "host_nation_ids": [site["nation_id"] for site in sites if site.get("nation_id") is not None],
        "host_ballpark_ids": [site.get("ballpark_id") for site in sites],
        "host_nation_id": first["nation_id"] if first else tournament.host_nation_id,
        "host_nation_name": first["nation_name"] if first else None,
        "host_ballpark_id": first["ballpark_id"] if first else tournament.host_ballpark_id,
        "host_ballpark_name": first["ballpark_name"] if first else None,
        "host_ballpark_city": first["ballpark_city"] if first else None,
        "host_ballpark_country": first["ballpark_country"] if first else None,
        "host_site": host_site_label(db, tournament),
        "host_pool": host_pool_for_tournament(tournament),
        "host_uses_home_ballparks": uses_home_ballparks(tournament),
        "host_conflict_warning": conflict,
        "host_recurrence": effective_host_recurrence(tournament),
    }


def _sites_from_id_lists(payload: dict[str, Any]) -> list[dict[str, int | None]]:
    nations = payload.get("host_nation_ids")
    parks = payload.get("host_ballpark_ids")
    nation_ids = [_optional_int(value) for value in nations] if isinstance(nations, list) else []
    park_ids = [_optional_int(value) for value in parks] if isinstance(parks, list) else []
    count = max(len(nation_ids), len(park_ids))
    sites: list[dict[str, int | None]] = []
    for index in range(count):
        nation_id = nation_ids[index] if index < len(nation_ids) else None
        ballpark_id = park_ids[index] if index < len(park_ids) else None
        if nation_id is None and ballpark_id is None:
            continue
        sites.append({"nation_id": nation_id, "ballpark_id": ballpark_id})
    return sites


def _site_from_pool_city(db: Session, city: dict[str, str]) -> dict[str, Any] | None:
    city_name = city.get("city")
    country = city.get("country")
    park = None
    if city_name and country:
        park = db.scalar(
            select(Ballpark).where(Ballpark.city == city_name, Ballpark.country == country).limit(1)
        )
    nation = db.scalar(select(Nation).where(Nation.name == country)) if country else None
    if park is None and nation is None:
        return None
    return {
        "nation_id": nation.id if nation else None,
        "ballpark_id": park.id if park else None,
    }


def _pool_index_for_site(db: Session, pool: list[dict[str, str]], site: dict[str, Any]) -> int | None:
    park = db.get(Ballpark, site["ballpark_id"]) if site.get("ballpark_id") else None
    if park is not None:
        for index, row in enumerate(pool):
            if row.get("city") == park.city and row.get("country") == park.country:
                return index
    nation = db.get(Nation, site["nation_id"]) if site.get("nation_id") else None
    if nation is not None:
        for index, row in enumerate(pool):
            if row.get("country") == nation.name:
                return index
    return None


def _carry_stage(target: dict[str, Any], source: dict[str, Any] | None) -> dict[str, Any]:
    if source is None:
        return target
    if source.get("stage_scope") == "all":
        target["stage_scope"] = "all"
    elif source.get("stage_number") is not None:
        target["stage_number"] = source["stage_number"]
        target["stage_scope"] = "stage"
    return target


def advance_host_sites(db: Session, source: Tournament) -> list[dict[str, Any]] | None:
    """Next edition's hosts: the following N cities in the template pool."""
    pool = host_pool_for_tournament(source)
    if not pool:
        return None
    current = effective_host_sites(source)
    count = max(1, len(current))
    start: int | None = None
    if current:
        located = [
            index
            for index in (_pool_index_for_site(db, pool, site) for site in current)
            if index is not None
        ]
        if located:
            start = (max(located) + 1) % len(pool)
    if start is None:
        step = max(1, int(source.recurrence_years or 1))
        next_slot = (int(source.season) // step) + 1
        start = (next_slot * count) % len(pool)

    advanced: list[dict[str, Any]] = []
    for offset in range(count):
        city = pool[(start + offset) % len(pool)]
        site = _site_from_pool_city(db, city)
        if site is None:
            continue
        prior = current[offset] if offset < len(current) else None
        advanced.append(_carry_stage(site, prior))
    return advanced or None


def clone_host_fields(db: Session, source: Tournament) -> dict[str, Any]:
    """Host fields for a recurring clone. Clear empties; Advance fills the next slice."""
    mode = effective_host_recurrence(source)
    sites = advance_host_sites(db, source) if mode == "advance" else None
    first = sites[0] if sites else None
    return {
        "host_recurrence": mode,
        "host_sites": sites,
        "host_nation_ids": [site["nation_id"] for site in sites if site.get("nation_id") is not None]
        if sites
        else None,
        "host_ballpark_ids": [site.get("ballpark_id") for site in sites] if sites else None,
        "host_nation_id": first["nation_id"] if first else None,
        "host_ballpark_id": first["ballpark_id"] if first else None,
    }


def ensure_host_recurrence(tournament: Tournament, payload: dict[str, Any]) -> None:
    """Persist Clear vs Advance. Home-ballpark series stay Clear."""
    if uses_home_ballparks(tournament):
        tournament.host_recurrence = "clear"
        return
    if "host_recurrence" in payload:
        raw = str(payload.get("host_recurrence") or "").strip().lower()
        tournament.host_recurrence = raw if raw in {"clear", "advance"} else default_host_recurrence(tournament)
        return
    if tournament.host_recurrence in {"clear", "advance"}:
        return
    tournament.host_recurrence = default_host_recurrence(tournament)


def apply_host_payload(db: Session, tournament: Tournament, payload: dict[str, Any]) -> None:
    """Apply host fields from create/update payload (host_sites or legacy scalars)."""
    if any(key in payload for key in HOST_PAYLOAD_KEYS if key != "host_recurrence"):
        if "host_sites" in payload:
            sync_edition_host_sites(db, tournament, payload.get("host_sites"))
        elif "host_nation_ids" in payload or "host_ballpark_ids" in payload:
            sync_edition_host_sites(db, tournament, _sites_from_id_lists(payload))
        elif "host_nation_id" in payload or "host_ballpark_id" in payload:
            nation_id = payload.get("host_nation_id")
            ballpark_id = payload.get("host_ballpark_id")
            if nation_id is None and ballpark_id is None:
                sync_edition_host_sites(db, tournament, [])
            else:
                sync_edition_host_sites(
                    db,
                    tournament,
                    [{"nation_id": nation_id, "ballpark_id": ballpark_id}],
                )
    ensure_host_recurrence(tournament, payload)
