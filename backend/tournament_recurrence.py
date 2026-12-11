"""
FILE GUIDE — tournament recurrence / cadence
============================================
What this file does:
    Decides whether a recurring tournament should get a new edition in a given
    season year (cadence = years between editions).

Who calls it:
    postseason_seed.create_tournaments_from_specs and prepare_new_season
    rollover helpers.

Key concepts:
    - Cadence is Tournament.recurrence_years (UI label "Cadence").
    - Anchor season is the earliest prior edition (or the seed start year).
    - Off-cadence seasons skip creation so the calendar auto-advances.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.models import (
    QualifierSpot,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGroup,
    TournamentStage,
)

_GROUP_STAGE_FORMATS = frozenset({"pool_play", "round_robin", "swiss", "swiss_pool_race"})

# Plain: Postseason I (and legacy "postseason") default to yearly editions.
POSTSEASON_I_TYPES = frozenset({"postseason_i", "postseason"})

# Runtime sim state that must not carry into a new season edition.
# Mirrors postseason_seed._BRACKET_RUNTIME_CONFIG_KEYS — keep both in sync.
STAGE_RUNTIME_CONFIG_KEYS = frozenset(
    {
        "series_wins",
        "slot_meta",
        "loss_counts",
        "me_state",
        "me_slots",
        "me_waves",
        "me_team_count",
        "me_format",
        "me_grand_final_slots",
        "entry_pool_ranks",
        "entry_pool_groups",
    }
)


def strip_stage_runtime_config(config: dict | None) -> dict:
    """Return stage config without series/bracket progress from a prior edition."""
    cleaned = dict(config or {})
    for key in STAGE_RUNTIME_CONFIG_KEYS:
        cleaned.pop(key, None)
    return cleaned


def flatten_entry_config_auto_pots(entry_config: dict | None) -> dict | None:
    """Drop last edition's grouped nation pots; keep a flat nation_ids list."""
    if not isinstance(entry_config, dict):
        return entry_config
    groups = entry_config.get("groups") or []
    if not groups:
        return dict(entry_config)
    nation_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in entry_config.get("nation_ids") or []:
        try:
            nation_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if nation_id not in seen:
            seen.add(nation_id)
            nation_ids.append(nation_id)
    for group in groups:
        for raw_id in (group or {}).get("nation_ids") or []:
            try:
                nation_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if nation_id not in seen:
                seen.add(nation_id)
                nation_ids.append(nation_id)
    flattened = dict(entry_config)
    flattened.pop("groups", None)
    if nation_ids:
        flattened["nation_ids"] = nation_ids
    return flattened


def _stage_keeps_groups(stage: TournamentStage) -> bool:
    return bool((stage.config or {}).get("keep_groups"))


def _clone_group_stage_config(db: Session, stage: TournamentStage, config: dict) -> dict:
    """Clone pool/Swiss config: keep names/pins; snapshot pots only when Keep groups."""
    cloned = dict(config)
    keep = _stage_keeps_groups(stage)
    cloned["keep_groups"] = True if keep else False
    names = [group.name for group in stage.groups]
    if not names:
        names = [spec.get("name") for spec in (cloned.get("groups") or []) if spec.get("name")]
    previous_by_name = {
        spec.get("name"): spec for spec in (cloned.get("groups") or []) if spec.get("name")
    }
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    group_rows = {group.name: group for group in stage.groups}
    cloned_groups: list[dict] = []
    for name in names:
        spec: dict[str, Any] = {"name": name}
        previous = previous_by_name.get(name) or {}
        pinned = list(previous.get("team_ids") or [])
        if keep:
            group_row = group_rows.get(name)
            auto_ids = (
                [entry.team_id for entry in entries if entry.group_id == group_row.id]
                if group_row is not None
                else []
            )
            seen: set[int] = set()
            team_ids: list[int] = []
            for team_id in pinned + auto_ids:
                if team_id in seen:
                    continue
                seen.add(team_id)
                team_ids.append(team_id)
            if team_ids:
                spec["team_ids"] = team_ids
        elif pinned:
            spec["team_ids"] = pinned
        cloned_groups.append(spec)
    if cloned_groups:
        cloned["groups"] = cloned_groups
    if not keep:
        cloned.pop("keep_groups", None)
    return cloned


def default_recurrence_for_tournament_type(tournament_type: str | None) -> tuple[bool, int | None]:
    """Return (is_recurring, recurrence_years) create defaults for a tournament type."""
    if tournament_type in POSTSEASON_I_TYPES or tournament_type == "gac":
        return True, 1
    return False, None


def resolve_create_recurrence(
    payload: dict[str, Any],
    tournament_type: str | None,
) -> tuple[bool, int | None]:
    """Resolve create-time recurrence from payload; Postseason I defaults to yearly."""
    default_recurring, default_years = default_recurrence_for_tournament_type(tournament_type)
    is_recurring = bool(payload["is_recurring"]) if "is_recurring" in payload else default_recurring
    if not is_recurring:
        return False, None
    raw_years = payload.get("recurrence_years") if "recurrence_years" in payload else None
    if raw_years not in (None, ""):
        return True, int(raw_years)
    if default_years is not None:
        return True, default_years
    return True, None


def repair_postseason_i_yearly_recurrence(db: Session) -> int:
    """Make non-recurring / missing-cadence Postseason I events yearly.

    Safe config-only repair: does not wipe results, stages, or entries. Leaves
    intentional custom cadences (recurrence_years >= 1 while already recurring) alone.
    """
    updated = 0
    rows = db.scalars(select(Tournament).where(Tournament.type.in_(tuple(POSTSEASON_I_TYPES)))).all()
    for row in rows:
        if not row.is_recurring:
            row.is_recurring = True
            row.recurrence_years = 1
            updated += 1
            continue
        try:
            years = int(row.recurrence_years) if row.recurrence_years is not None else 0
        except (TypeError, ValueError):
            years = 0
        if years < 1:
            row.recurrence_years = 1
            updated += 1
    return updated


def recurrence_interval(recurrence_years: int | None) -> int:
    """Normalize cadence to a positive year step (minimum 1)."""
    try:
        return max(1, int(recurrence_years or 1))
    except (TypeError, ValueError):
        return 1


def occurs_in_season(
    season: int,
    *,
    anchor_season: int,
    recurrence_years: int | None,
    is_recurring: bool = True,
) -> bool:
    """True when a tournament edition should exist for ``season``.

    Non-recurring events only occur in the anchor season. Recurring events occur
    every ``recurrence_years`` years counted from the anchor.
    """
    if not is_recurring:
        return int(season) == int(anchor_season)
    step = recurrence_interval(recurrence_years)
    return (int(season) - int(anchor_season)) % step == 0


def tournament_occurs_in_season(
    season: int,
    *,
    is_recurring: bool,
    recurrence_years: int | None,
    anchor_season: int,
) -> bool:
    """Alias used by postseason_seed (keyword order matches call sites)."""
    return occurs_in_season(
        season,
        anchor_season=anchor_season,
        recurrence_years=recurrence_years,
        is_recurring=is_recurring,
    )


def tournament_identity_key(tournament: Tournament | dict) -> str:
    """Stable identity across seasonal editions (abbreviation preferred)."""
    if isinstance(tournament, dict):
        abbr = (tournament.get("abbreviation") or "").strip()
        name = (tournament.get("name") or "").strip()
    else:
        abbr = (tournament.abbreviation or "").strip()
        name = (tournament.name or "").strip()
    if abbr:
        return f"abbr:{abbr.lower()}"
    return f"name:{name.lower()}"


def _prior_editions(db: Session, *, abbreviation: str | None, name: str, before_season: int) -> list[Tournament]:
    clauses = [Tournament.season < before_season]
    if abbreviation:
        clauses.append(
            or_(
                Tournament.abbreviation == abbreviation,
                and_(Tournament.abbreviation.is_(None), Tournament.name == name),
            )
        )
    else:
        clauses.append(Tournament.name == name)
    return list(
        db.scalars(select(Tournament).where(and_(*clauses)).order_by(Tournament.season.asc(), Tournament.id.asc())).all()
    )


def should_create_edition(
    db: Session,
    *,
    season: int,
    name: str,
    abbreviation: str | None = None,
    is_recurring: bool = True,
    recurrence_years: int | None = 1,
    default_anchor_season: int,
) -> bool:
    """Decide whether to create a tournament edition for ``season``.

    Prefers cadence settings from the latest prior edition so user edits to
    Cadence take effect on future seasons. Falls back to the provided defaults
    (usually the seed spec) when no prior edition exists.
    """
    priors = _prior_editions(db, abbreviation=abbreviation, name=name, before_season=season)
    if priors:
        latest = priors[-1]
        return occurs_in_season(
            season,
            anchor_season=priors[0].season,
            recurrence_years=latest.recurrence_years,
            is_recurring=bool(latest.is_recurring),
        )
    return occurs_in_season(
        season,
        anchor_season=default_anchor_season,
        recurrence_years=recurrence_years,
        is_recurring=is_recurring,
    )


def _stage_number_lookup(stages: list[TournamentStage]) -> dict[int, int]:
    return {stage.id: stage.stage_number for stage in stages}


def _group_name(db: Session, group_id: int | None) -> str | None:
    if group_id is None:
        return None
    group = db.get(TournamentGroup, group_id)
    return group.name if group is not None else None


def build_clone_payload(db: Session, source: Tournament, *, season: int) -> dict:
    """Build a create-tournament payload for a new season edition of ``source``."""
    from backend.tournament_host_selection import clone_host_fields

    host_clone = clone_host_fields(db, source)
    stages = sorted(
        (stage for stage in source.stages if stage.stage_number != 0),
        key=lambda stage: stage.stage_number,
    )
    stage_numbers = _stage_number_lookup(stages)
    stage_payloads: list[dict] = []
    for stage in stages:
        rules = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)
        ).all()
        groups = [{"name": group.name} for group in stage.groups]
        cloned_config = strip_stage_runtime_config(stage.config)
        if stage.format in _GROUP_STAGE_FORMATS:
            cloned_config = _clone_group_stage_config(db, stage, cloned_config)
        stage_payloads.append(
            {
                "stage_number": stage.stage_number,
                "name": stage.name,
                "format": stage.format,
                # Plain: never clone series_wins / me_state — that ghosts-completes next year.
                "config": cloned_config,
                "status": "pending",
                "current_bracket_round": None,
                "groups": groups,
                "advancement_rules": [
                    {
                        "to_stage": stage_numbers[rule.to_stage_id],
                        "from_group": _group_name(db, rule.from_group_id),
                        "to_group": _group_name(db, rule.to_group_id),
                        "qualifier_type": rule.qualifier_type,
                        "spots": rule.spots,
                    }
                    for rule in rules
                    if rule.to_stage_id in stage_numbers
                ],
            }
        )

    qualifier_spots = []
    from backend.qualifier_targets import clone_qualifier_spot_payload

    for spot in db.scalars(
        select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)
    ).all():
        # Recipe spots are rebuilt from the recipe so last year's club is not locked in.
        if getattr(spot, "recipe_id", None) is not None:
            continue
        qualifier_spots.append(clone_qualifier_spot_payload(db, spot, source=source, clone_season=season))

    from backend.berth_recipes import recipe_clone_payload
    from backend.models import BerthRecipe

    berth_recipes = [
        recipe_clone_payload(recipe)
        for recipe in db.scalars(
            select(BerthRecipe).where(BerthRecipe.source_tournament_id == source.id).order_by(BerthRecipe.id)
        ).all()
    ]

    entry_config = dict(source.entry_config) if isinstance(source.entry_config, dict) else source.entry_config
    keep_entry_pots = any(
        stage.format in _GROUP_STAGE_FORMATS and _stage_keeps_groups(stage) for stage in stages
    )
    if isinstance(entry_config, dict) and not keep_entry_pots:
        entry_config = flatten_entry_config_auto_pots(entry_config)

    return {
        "name": source.name,
        "abbreviation": source.abbreviation,
        "type": source.type,
        "team_source": source.team_source,
        "age_band": source.age_band,
        "age_year": source.age_year,
        "season": season,
        "phase": source.phase,
        "league_id": source.league_id,
        "entry_config": entry_config,
        "logo_path": source.logo_path,
        "status": "upcoming",
        "is_recurring": bool(source.is_recurring),
        "recurrence_years": source.recurrence_years,
        "host_cities": source.host_cities,
        "host_city_rotation": source.host_city_rotation,
        # Clear drops edition hosts. Advance copies the next slice of the pool.
        **host_clone,
        "prestige": source.prestige,
        "family_key": getattr(source, "family_key", None),
        "family_tier": getattr(source, "family_tier", None),
        "stages": stage_payloads,
        "qualifier_spots": qualifier_spots,
        "berth_recipes": berth_recipes,
    }


def ensure_history_recurring_editions(
    db: Session,
    season: int,
    *,
    skip_identities: set[str] | None = None,
) -> list[Tournament]:
    """Clone recurring user/custom tournaments into ``season`` when cadence is due.

    Seed-spec identities should be passed in ``skip_identities`` so
    ``create_tournaments_from_specs`` remains the source of truth for those.
    """
    from backend.creation import create_tournament_from_payload

    skip = skip_identities or set()
    priors = list(
        db.scalars(
            select(Tournament)
            .where(and_(Tournament.season < season, Tournament.is_recurring.is_(True)))
            .order_by(Tournament.season.asc(), Tournament.id.asc())
        ).all()
    )
    by_identity: dict[str, list[Tournament]] = {}
    for tournament in priors:
        key = tournament_identity_key(tournament)
        by_identity.setdefault(key, []).append(tournament)

    created: list[Tournament] = []
    for key, editions in by_identity.items():
        if key in skip:
            continue
        latest = editions[-1]
        # Family ladders (World Baseball League) are created by their own ensure_*,
        # so a generic clone cannot re-seed them by last year's Elo list.
        if getattr(latest, "family_key", None):
            continue
        if not occurs_in_season(
            season,
            anchor_season=editions[0].season,
            recurrence_years=latest.recurrence_years,
            is_recurring=True,
        ):
            continue

        existing = None
        if latest.abbreviation:
            existing = db.scalar(
                select(Tournament).where(
                    and_(Tournament.season == season, Tournament.abbreviation == latest.abbreviation)
                )
            )
        if existing is None:
            existing = db.scalar(
                select(Tournament).where(and_(Tournament.season == season, Tournament.name == latest.name))
            )
        if existing is not None:
            continue

        created.append(create_tournament_from_payload(db, build_clone_payload(db, latest, season=season)))
    return created
