"""
FILE GUIDE — next-edition tournament berths (SIM-48)
====================================================
What this file does:
    Resolves "this edition / next edition of tournament X" into QualifierSpot
    target_season + pending target_tournament_id, then binds pending spots when
    that edition is created. Recurrence clones keep the relative year offset.

    A less-frequent source covers destination editions until it plays again
    (cadence gap). Biennial X → next edition of yearly Y creates berths for
    the next two Ys, not only source.season + 1.

Who calls it:
    creation.create/update tournament payloads, tournament_recurrence clones,
    assemble/inbound listing, SIM-44 duplicate repair grouping.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import QualifierSpot, Tournament
from backend.tournament_recurrence import occurs_in_season, recurrence_interval, tournament_identity_key

SELF_SERIES_KEY = "__self__"
EDITION_THIS = "this"
EDITION_NEXT = "next"


def normalize_series_key(value: str | None) -> str | None:
    """Return a stored series key, or None for pending/blank."""
    key = (value or "").strip()
    if not key or key in {"__pending__", "pending"}:
        return None
    return key


def series_key_for_tournament(tournament: Tournament | None) -> str | None:
    """Stable series identity (abbr preferred, else name)."""
    if tournament is None:
        return None
    return tournament_identity_key(tournament)


def find_edition_for_series(db: Session, series_key: str | None, season: int) -> Tournament | None:
    """Return the tournament edition for ``series_key`` in ``season``, if any."""
    key = normalize_series_key(series_key)
    if not key or key == SELF_SERIES_KEY:
        return None
    rows = list(
        db.scalars(
            select(Tournament).where(Tournament.season == int(season)).order_by(Tournament.id.desc())
        ).all()
    )
    for row in rows:
        if tournament_identity_key(row) == key:
            return row
    return None


def latest_edition_for_series(db: Session, series_key: str | None) -> Tournament | None:
    """Return the most recent edition of ``series_key``, if any."""
    key = normalize_series_key(series_key)
    if not key or key == SELF_SERIES_KEY:
        return None
    rows = list(db.scalars(select(Tournament).order_by(Tournament.season.desc(), Tournament.id.desc())).all())
    for row in rows:
        if tournament_identity_key(row) == key:
            return row
    return None


def source_cadence_years(source: Tournament) -> int:
    """Years until this source plays again (1 if non-recurring)."""
    if not getattr(source, "is_recurring", False):
        return 1
    return recurrence_interval(source.recurrence_years)


def coverage_seasons(source: Tournament, edition: str) -> list[int]:
    """Destination seasons covered by one authored this/next berth.

    Next edition starts at source.season + 1 and runs through the year of the
    source's next playing (cadence years). This edition starts at source.season.
    Yearly sources still cover exactly one destination season.
    """
    cadence = source_cadence_years(source)
    start = int(source.season) + (1 if edition == EDITION_NEXT else 0)
    return list(range(start, start + cadence))


def destination_occurs_in_season(
    db: Session,
    series_key: str | None,
    season: int,
    *,
    source: Tournament,
) -> bool:
    """True when the destination series is expected to have an edition in ``season``."""
    key = normalize_series_key(series_key)
    source_key = series_key_for_tournament(source)
    if key and source_key and key == source_key:
        return occurs_in_season(
            int(season),
            anchor_season=int(source.season),
            recurrence_years=source.recurrence_years,
            is_recurring=bool(source.is_recurring),
        )
    if find_edition_for_series(db, key, season) is not None:
        return True
    sample = latest_edition_for_series(db, key)
    if sample is None:
        return True
    return occurs_in_season(
        int(season),
        anchor_season=int(sample.season),
        recurrence_years=sample.recurrence_years,
        is_recurring=bool(sample.is_recurring),
    )


def intended_series_key(db: Session, spot: QualifierSpot) -> str | None:
    """Series the berth is aimed at (stored key, target row, or self next-edition)."""
    stored = normalize_series_key(getattr(spot, "target_series_key", None))
    if stored == SELF_SERIES_KEY:
        source = db.get(Tournament, spot.source_tournament_id) if spot.source_tournament_id else None
        return series_key_for_tournament(source)
    if stored:
        return stored
    if spot.target_tournament_id:
        target = db.get(Tournament, spot.target_tournament_id)
        return series_key_for_tournament(target)
    source = db.get(Tournament, spot.source_tournament_id) if spot.source_tournament_id else None
    if source is not None and int(spot.target_season) > int(source.season):
        return series_key_for_tournament(source)
    return None


def resolve_qualifier_destination(
    db: Session,
    *,
    source: Tournament,
    qualifier: dict,
) -> tuple[int, int | None, str | None]:
    """Map authoring payload to one (target_season, target_tournament_id, target_series_key).

    Next edition's first season is ``source.season + 1``. Cadence-gap expansion
    (biennial source → multiple yearly destinations) is ``expand_qualifier_destinations``.
    CSV can still send an explicit ``target_season``.
    """
    edition = str(qualifier.get("edition") or "").strip().lower()
    raw_season = qualifier.get("target_season")
    if edition == EDITION_NEXT:
        target_season = int(source.season) + 1
    elif edition == EDITION_THIS:
        target_season = int(source.season)
    elif raw_season not in (None, ""):
        target_season = int(raw_season)
    else:
        target_season = int(source.season)

    series_key = normalize_series_key(qualifier.get("target_series_key"))
    raw_target_id = qualifier.get("target_tournament_id")
    if raw_target_id == "":
        raw_target_id = None
    target_id = int(raw_target_id) if raw_target_id is not None else None

    if series_key == SELF_SERIES_KEY:
        series_key = series_key_for_tournament(source)
    elif series_key is None and target_id is not None:
        pointed = db.get(Tournament, target_id)
        if pointed is not None:
            series_key = series_key_for_tournament(pointed)

    resolved_id = None
    if series_key:
        found = find_edition_for_series(db, series_key, target_season)
        resolved_id = found.id if found is not None else None
    elif target_id is not None:
        pointed = db.get(Tournament, target_id)
        if pointed is not None and int(pointed.season) == int(target_season):
            resolved_id = pointed.id
            series_key = series_key_for_tournament(pointed)

    return target_season, resolved_id, series_key


def expand_qualifier_destinations(
    db: Session,
    *,
    source: Tournament,
    qualifier: dict,
) -> list[tuple[int, int | None, str | None]]:
    """Return destination seasons for one authored this/next berth.

    When ``edition`` is this/next, cover destination editions until the source
    plays again. Explicit ``target_season`` without edition (CSV / recurrence
    clone) stays a single season so relative offsets are not re-expanded.
    """
    edition = str(qualifier.get("edition") or "").strip().lower()
    primary_season, primary_id, series_key = resolve_qualifier_destination(
        db, source=source, qualifier=qualifier
    )
    if edition not in {EDITION_THIS, EDITION_NEXT}:
        return [(primary_season, primary_id, series_key)]

    destinations: list[tuple[int, int | None, str | None]] = []
    for season in coverage_seasons(source, edition):
        if not destination_occurs_in_season(db, series_key, season, source=source):
            continue
        found = find_edition_for_series(db, series_key, season) if series_key else None
        destinations.append((int(season), found.id if found is not None else None, series_key))
    if destinations:
        return destinations
    return [(primary_season, primary_id, series_key)]


def bind_pending_qualifier_spots(db: Session, tournament: Tournament) -> int:
    """Point pending next-edition (or same-season pending) spots at this new edition."""
    identity = series_key_for_tournament(tournament)
    if not identity:
        return 0
    spots = list(
        db.scalars(select(QualifierSpot).where(QualifierSpot.target_season == int(tournament.season))).all()
    )
    changed = 0
    for spot in spots:
        intended = intended_series_key(db, spot)
        if intended != identity:
            continue
        if spot.target_tournament_id != tournament.id:
            spot.target_tournament_id = tournament.id
            changed += 1
        stored = normalize_series_key(getattr(spot, "target_series_key", None))
        if stored in (None, SELF_SERIES_KEY):
            spot.target_series_key = identity
            changed += 1
    if changed:
        db.flush()
    return changed


def source_league_id_for_qualifier(tournament: Tournament, qualifier: dict) -> int | None:
    """League id for a berth row: explicit payload, else playoff league for league_* types."""
    raw = qualifier.get("source_league_id")
    if raw not in (None, ""):
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    qualifier_type = str(qualifier.get("qualifier_type") or "")
    if qualifier_type.startswith("league_") and tournament.league_id is not None:
        return int(tournament.league_id)
    return None


def inferred_source_league_id(db: Session, spot: QualifierSpot) -> int | None:
    """Stored league id, or the source tournament's league when a clone dropped it."""
    if spot.source_league_id is not None:
        return int(spot.source_league_id)
    if not spot.source_tournament_id:
        return None
    source = db.get(Tournament, spot.source_tournament_id)
    if source is None or source.league_id is None:
        return None
    return int(source.league_id)


def clone_qualifier_spot_payload(
    db: Session,
    spot: QualifierSpot,
    *,
    source: Tournament,
    clone_season: int,
) -> dict:
    """Copy an outbound berth onto a new edition, preserving this/next offset."""
    offset = int(spot.target_season) - int(source.season)
    target_season = int(clone_season) + offset
    series_key = intended_series_key(db, spot)
    found = find_edition_for_series(db, series_key, target_season) if series_key else None
    source_league_id = spot.source_league_id
    if source_league_id is None:
        source_league_id = source.league_id
    return {
        "target_season": target_season,
        "target_tournament_id": found.id if found is not None else None,
        "target_series_key": series_key,
        "qualifier_type": spot.qualifier_type,
        "spots": spot.spots,
        "notes": spot.notes,
        "source_league_id": source_league_id,
    }


def spots_targeting_tournament(db: Session, tournament: Tournament) -> list[QualifierSpot]:
    """Inbound berths for this edition: bound id or pending series+season match."""
    identity = series_key_for_tournament(tournament)
    season = int(tournament.season)
    candidates = list(
        db.scalars(select(QualifierSpot).where(QualifierSpot.target_season == season)).all()
    )
    matched: list[QualifierSpot] = []
    for spot in candidates:
        if spot.target_tournament_id == tournament.id:
            matched.append(spot)
            continue
        if spot.target_tournament_id is not None:
            continue
        intended = intended_series_key(db, spot)
        if intended and identity and intended == identity:
            matched.append(spot)
    if matched:
        return matched
    return [
        spot
        for spot in candidates
        if spot.target_tournament_id is None and not normalize_series_key(getattr(spot, "target_series_key", None))
    ]


def canonical_berth_group_key(
    spot: QualifierSpot,
    *,
    tournaments: dict[int, Tournament],
) -> tuple:
    """Uniqueness key: series+season so unbound and bound next-edition rows collapse."""
    source = tournaments.get(spot.source_tournament_id) if spot.source_tournament_id else None
    league_id = spot.source_league_id or (source.league_id if source is not None else None)
    source_season = source.season if source is not None else spot.target_season
    series_key = normalize_series_key(getattr(spot, "target_series_key", None))
    if series_key == SELF_SERIES_KEY:
        series_key = series_key_for_tournament(source)
    if not series_key and spot.target_tournament_id:
        series_key = series_key_for_tournament(tournaments.get(spot.target_tournament_id))
    return (
        series_key or spot.target_tournament_id,
        int(spot.target_season),
        spot.qualifier_type,
        league_id or spot.source_tournament_id,
        source_season,
        getattr(spot, "source_stage_number", None),
        getattr(spot, "recipe_slot", None),
    )


def series_display_name(db: Session, series_key: str | None) -> str | None:
    """Human label for a series key when the target row does not exist yet."""
    from backend.wbl import rewrite_legacy_brand_text, tournament_display_name

    key = normalize_series_key(series_key)
    if not key or key == SELF_SERIES_KEY:
        return None
    if key.startswith("abbr:"):
        abbr = key[5:]
        row = db.scalar(
            select(Tournament)
            .where(Tournament.abbreviation.ilike(abbr))
            .order_by(Tournament.season.desc(), Tournament.id.desc())
        )
        if row is not None:
            return tournament_display_name(row)
        return abbr.upper()
    if key.startswith("name:"):
        return rewrite_legacy_brand_text(key[5:])
    return rewrite_legacy_brand_text(key)
