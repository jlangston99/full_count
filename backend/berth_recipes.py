"""
FILE GUIDE — named berth recipes (SIM-299)
==========================================
What this file does:
    Turns one authored recipe (stage champion, finalists, top N from a stage,
    league playoff berths, or a league table with no playoffs) into QualifierSpot
    rows. Recurrence copies the recipe, not last year's clubs. Spots stay empty
    until the source finishes. League-table GAC bids can also be authored from
    Edit League without a playoff tournament.

Who calls it:
    creation create/update, tournament_recurrence clones, tournament detail API.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import BerthRecipe, CurrentSeasonState, League, LeagueDivision, QualifierSpot, Tournament
from backend.qualifier_targets import (
    SELF_SERIES_KEY,
    expand_qualifier_destinations,
    normalize_series_key,
    source_league_id_for_qualifier,
)

RECIPE_CHAMPION = "champion"
RECIPE_FINALISTS = "finalists"
RECIPE_TOP_N_STAGE = "top_n_stage"
RECIPE_LEAGUE_PLAYOFF = "league_playoff"
RECIPE_LEAGUE_TABLE = "league_table"
# SIM-306: inclusive table places (1–4, 5–8, 9–12) and per-group rank.
RECIPE_FINISH_BAND = "finish_band"
RECIPE_GROUP_WINNERS = "group_winners"
RECIPE_GROUP_NON_WINNERS = "group_non_winners"

RECIPE_KINDS = frozenset(
    {
        RECIPE_CHAMPION,
        RECIPE_FINALISTS,
        RECIPE_TOP_N_STAGE,
        RECIPE_LEAGUE_PLAYOFF,
        RECIPE_LEAGUE_TABLE,
        RECIPE_FINISH_BAND,
        RECIPE_GROUP_WINNERS,
        RECIPE_GROUP_NON_WINNERS,
    }
)

_LEAGUE_TABLE_GAC_TYPES = frozenset({"league_champion", "league_top_n"})

PLAYOFF_TOP_N = "top_n"
PLAYOFF_DIVISION_WILDCARDS = "division_wildcards"

FILL_PENDING = "pending"
FILL_IN = "in"
FILL_BACKFILLED = "backfilled"

_KIND_LABELS = {
    RECIPE_CHAMPION: "Stage champion",
    RECIPE_FINALISTS: "Finalists",
    RECIPE_TOP_N_STAGE: "Top N from stage",
    RECIPE_LEAGUE_PLAYOFF: "League playoff berths",
    RECIPE_LEAGUE_TABLE: "League table berths (no playoffs)",
    RECIPE_FINISH_BAND: "Finish band",
    RECIPE_GROUP_WINNERS: "Group winners",
    RECIPE_GROUP_NON_WINNERS: "Rest of the groups",
}


def recipe_label(kind: str | None) -> str:
    """Human name for a recipe kind."""
    return _KIND_LABELS.get(kind or "", "Berth recipe")


def default_stage_number(tournament: Tournament) -> int:
    """Last authored stage (skip runtime Stage 0 tiebreakers)."""
    numbers = [
        int(stage.stage_number)
        for stage in (tournament.stages or [])
        if int(stage.stage_number or 0) > 0
    ]
    return max(numbers) if numbers else 1


def playoff_field_size(
    db: Session,
    *,
    league_id: int | None,
    playoff_mode: str | None,
    top_n: int | None,
    wildcard_spots: int | None,
) -> int:
    """How many clubs one league-playoff recipe should award."""
    mode = playoff_mode or PLAYOFF_TOP_N
    if mode != PLAYOFF_DIVISION_WILDCARDS:
        return max(1, int(top_n or 1))
    division_count = 0
    if league_id is not None:
        division_count = int(
            db.scalar(
                select(func.count())
                .select_from(LeagueDivision)
                .where(LeagueDivision.league_id == int(league_id))
            )
            or 0
        )
    wildcards = max(0, int(wildcard_spots or 0))
    if division_count <= 0:
        return max(1, int(top_n or 0) + wildcards or 1)
    return division_count + wildcards


def _int_or_none(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize_recipe_payload(tournament: Tournament, raw: dict) -> dict:
    """Clean one authoring recipe into stored fields."""
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in RECIPE_KINDS:
        raise ValueError(
            "Berth recipe kind must be champion, finalists, top_n_stage, league_playoff, "
            "league_table, finish_band, group_winners, or group_non_winners."
        )
    edition = str(raw.get("edition") or "this").strip().lower()
    if edition not in {"this", "next"}:
        edition = "this"
    series_key = normalize_series_key(raw.get("target_series_key")) or SELF_SERIES_KEY
    stage_number = _int_or_none(raw.get("source_stage_number"))
    if kind in {
        RECIPE_CHAMPION,
        RECIPE_FINALISTS,
        RECIPE_TOP_N_STAGE,
        RECIPE_FINISH_BAND,
        RECIPE_GROUP_WINNERS,
        RECIPE_GROUP_NON_WINNERS,
    } and stage_number is None:
        stage_number = default_stage_number(tournament)
    place_from = _int_or_none(raw.get("place_from"))
    place_to = _int_or_none(raw.get("place_to"))
    spots = _int_or_none(raw.get("spots")) or _int_or_none(raw.get("top_n")) or 1
    spots = max(1, spots)
    if kind == RECIPE_FINISH_BAND:
        if place_from is None or place_to is None or place_from < 1 or place_to < place_from:
            raise ValueError("A finish band needs place_from and place_to (1-based, inclusive).")
        spots = place_to - place_from + 1
    playoff_mode = str(raw.get("playoff_mode") or "").strip().lower() or None
    if kind == RECIPE_LEAGUE_PLAYOFF:
        if playoff_mode not in {PLAYOFF_TOP_N, PLAYOFF_DIVISION_WILDCARDS}:
            playoff_mode = PLAYOFF_TOP_N
    else:
        playoff_mode = None
    top_n = _int_or_none(raw.get("top_n"))
    if kind in {RECIPE_TOP_N_STAGE, RECIPE_LEAGUE_TABLE}:
        top_n = spots
    wildcard_spots = _int_or_none(raw.get("wildcard_spots"))
    if kind == RECIPE_LEAGUE_PLAYOFF and playoff_mode == PLAYOFF_DIVISION_WILDCARDS:
        wildcard_spots = 0 if wildcard_spots is None else max(0, wildcard_spots)
    elif kind != RECIPE_LEAGUE_PLAYOFF:
        wildcard_spots = None
    league_id = _int_or_none(raw.get("source_league_id"))
    if league_id is None and kind in {RECIPE_LEAGUE_PLAYOFF, RECIPE_LEAGUE_TABLE} and tournament.league_id is not None:
        league_id = int(tournament.league_id)
    if kind == RECIPE_LEAGUE_TABLE and league_id is None:
        raise ValueError("League table berths need a source league.")
    notes = raw.get("notes")
    if isinstance(notes, str):
        notes = notes.strip() or None
    else:
        notes = None
    return {
        "kind": kind,
        "edition": edition,
        "target_series_key": series_key,
        "source_stage_number": stage_number
        if kind not in {RECIPE_LEAGUE_PLAYOFF, RECIPE_LEAGUE_TABLE}
        else None,
        "spots": spots,
        "playoff_mode": playoff_mode,
        "top_n": top_n if kind in {RECIPE_TOP_N_STAGE, RECIPE_LEAGUE_PLAYOFF, RECIPE_LEAGUE_TABLE} else None,
        "wildcard_spots": wildcard_spots,
        "source_league_id": league_id,
        "notes": notes,
        "place_from": place_from if kind == RECIPE_FINISH_BAND else None,
        "place_to": place_to if kind == RECIPE_FINISH_BAND else None,
        "incoming_id": _int_or_none(raw.get("id")),
    }


def spot_specs_for_recipe(db: Session, tournament: Tournament, recipe: BerthRecipe) -> list[dict]:
    """Qualifier rows one recipe should own. Does not write."""
    edition = recipe.edition or "this"
    series_key = recipe.target_series_key or SELF_SERIES_KEY
    notes = recipe.notes or recipe_label(recipe.kind)
    stage_number = recipe.source_stage_number
    common = {
        "edition": edition,
        "target_series_key": series_key,
        "notes": notes,
        "source_stage_number": stage_number,
    }
    kind = recipe.kind
    if kind == RECIPE_CHAMPION:
        rows = [
            {
                **common,
                "qualifier_type": "tournament_winner",
                "spots": 1,
                "recipe_slot": "champion",
            }
        ]
    elif kind == RECIPE_FINALISTS:
        rows = [
            {
                **common,
                "qualifier_type": "tournament_winner",
                "spots": 1,
                "recipe_slot": "champion",
            },
            {
                **common,
                "qualifier_type": "tournament_runner_up",
                "spots": 1,
                "recipe_slot": "runner_up",
            },
        ]
    elif kind == RECIPE_TOP_N_STAGE:
        count = max(1, int(recipe.top_n or recipe.spots or 1))
        rows = [
            {
                **common,
                "qualifier_type": "tournament_top_n",
                "spots": count,
                "recipe_slot": "top_n",
            }
        ]
    elif kind == RECIPE_LEAGUE_PLAYOFF:
        league_id = recipe.source_league_id or tournament.league_id
        mode = recipe.playoff_mode or PLAYOFF_TOP_N
        field_size = playoff_field_size(
            db,
            league_id=league_id,
            playoff_mode=mode,
            top_n=recipe.top_n or recipe.spots,
            wildcard_spots=recipe.wildcard_spots,
        )
        qualifier_type = "league_top_n" if mode == PLAYOFF_TOP_N else "league_playoff"
        rows = [
            {
                **common,
                "qualifier_type": qualifier_type,
                "spots": field_size,
                "recipe_slot": "playoff",
                "source_league_id": league_id,
                "source_stage_number": None,
            }
        ]
    elif kind == RECIPE_LEAGUE_TABLE:
        league_id = recipe.source_league_id or tournament.league_id
        count = max(1, int(recipe.top_n or recipe.spots or 1))
        rows = [
            {
                **common,
                "qualifier_type": "league_champion" if count == 1 else "league_top_n",
                "spots": count,
                "recipe_slot": "table",
                "source_league_id": league_id,
                "source_stage_number": None,
            }
        ]
    elif kind == RECIPE_FINISH_BAND:
        place_from = int(recipe.place_from or 1)
        place_to = int(recipe.place_to or place_from)
        width = max(1, place_to - place_from + 1)
        rows = [
            {
                **common,
                "qualifier_type": "finish_band",
                "spots": width,
                "recipe_slot": f"places:{place_from}-{place_to}",
                "place_from": place_from,
                "place_to": place_to,
            }
        ]
    elif kind == RECIPE_GROUP_WINNERS:
        rows = [
            {
                **common,
                "qualifier_type": "group_winners",
                "spots": max(1, int(recipe.spots or 1)),
                "recipe_slot": "group_winners",
            }
        ]
    elif kind == RECIPE_GROUP_NON_WINNERS:
        rows = [
            {
                **common,
                "qualifier_type": "group_non_winners",
                "spots": max(1, int(recipe.spots or 1)),
                "recipe_slot": "group_non_winners",
            }
        ]
    else:
        return []
    return rows


def _apply_recipe_fields(recipe: BerthRecipe, fields: dict) -> None:
    recipe.kind = fields["kind"]
    recipe.edition = fields["edition"]
    recipe.target_series_key = fields["target_series_key"]
    recipe.source_stage_number = fields["source_stage_number"]
    recipe.spots = fields["spots"]
    recipe.playoff_mode = fields["playoff_mode"]
    recipe.top_n = fields["top_n"]
    recipe.wildcard_spots = fields["wildcard_spots"]
    recipe.source_league_id = fields["source_league_id"]
    recipe.notes = fields["notes"]
    recipe.place_from = fields.get("place_from")
    recipe.place_to = fields.get("place_to")


def _spec_identity(spec: dict, season: int) -> tuple:
    return (
        spec["qualifier_type"],
        spec.get("recipe_slot"),
        int(season),
        spec.get("source_stage_number"),
    )


def _spot_identity(spot: QualifierSpot) -> tuple:
    return (
        spot.qualifier_type,
        spot.recipe_slot,
        int(spot.target_season),
        spot.source_stage_number,
    )


def rematerialize_recipe_spots(db: Session, tournament: Tournament, recipe: BerthRecipe) -> None:
    """Rebuild QualifierSpot rows for one recipe. Keeps a filled team when the slot still matches."""
    existing = list(
        db.scalars(select(QualifierSpot).where(QualifierSpot.recipe_id == recipe.id)).all()
    )
    unmatched = list(existing)
    desired_rows: list[dict] = []
    for spec in spot_specs_for_recipe(db, tournament, recipe):
        qualifier = {
            "edition": spec["edition"],
            "target_series_key": spec["target_series_key"],
            "qualifier_type": spec["qualifier_type"],
            "spots": spec["spots"],
            "source_league_id": spec.get("source_league_id"),
        }
        for target_season, target_tournament_id, target_series_key in expand_qualifier_destinations(
            db, source=tournament, qualifier=qualifier
        ):
            desired_rows.append(
                {
                    **spec,
                    "target_season": int(target_season),
                    "target_tournament_id": target_tournament_id,
                    "target_series_key": target_series_key,
                    "source_league_id": source_league_id_for_qualifier(tournament, qualifier)
                    if spec.get("source_league_id") is None
                    else spec.get("source_league_id"),
                }
            )

    table_only = recipe.kind == RECIPE_LEAGUE_TABLE
    source_tournament_id = None if table_only else tournament.id
    for row in desired_rows:
        identity = _spec_identity(row, row["target_season"])
        found = next((spot for spot in unmatched if _spot_identity(spot) == identity), None)
        if found is None:
            db.add(
                QualifierSpot(
                    target_season=row["target_season"],
                    target_tournament_id=row["target_tournament_id"],
                    target_series_key=row["target_series_key"],
                    source_tournament_id=source_tournament_id,
                    source_league_id=row.get("source_league_id"),
                    qualifier_type=row["qualifier_type"],
                    spots=int(row["spots"]),
                    notes=row.get("notes"),
                    status="pending",
                    recipe_id=recipe.id,
                    recipe_slot=row.get("recipe_slot"),
                    source_stage_number=row.get("source_stage_number"),
                    fill_state=FILL_PENDING,
                    place_from=row.get("place_from"),
                    place_to=row.get("place_to"),
                )
            )
            continue
        unmatched.remove(found)
        found.spots = int(row["spots"])
        found.notes = row.get("notes")
        found.target_season = row["target_season"]
        found.target_series_key = row["target_series_key"]
        found.target_tournament_id = row["target_tournament_id"]
        found.source_stage_number = row.get("source_stage_number")
        found.recipe_slot = row.get("recipe_slot")
        found.place_from = row.get("place_from")
        found.place_to = row.get("place_to")
        found.source_tournament_id = source_tournament_id
        if row.get("source_league_id") is not None:
            found.source_league_id = row["source_league_id"]
        # Plain: a recipe edit must not keep last year's club locked on a rewritten slot.
        if found.qualifier_type != row["qualifier_type"]:
            found.qualifier_type = row["qualifier_type"]
            found.assigned_team_id = None
            found.status = "pending"
            found.fill_state = FILL_PENDING

    for spot in unmatched:
        db.delete(spot)
    db.flush()


def sync_berth_recipes(db: Session, tournament: Tournament, payloads: list[dict] | None) -> None:
    """Replace this tournament's recipes from the authoring payload and rebuild their spots."""
    if payloads is None:
        return
    existing = list(
        db.scalars(
            select(BerthRecipe).where(BerthRecipe.source_tournament_id == tournament.id)
        ).all()
    )
    by_id = {recipe.id: recipe for recipe in existing}
    kept: set[int] = set()
    for raw in payloads:
        fields = normalize_recipe_payload(tournament, raw)
        recipe = by_id.get(fields["incoming_id"]) if fields["incoming_id"] else None
        if recipe is None:
            recipe = BerthRecipe(source_tournament_id=tournament.id, kind=fields["kind"])
            db.add(recipe)
            db.flush()
        _apply_recipe_fields(recipe, fields)
        db.flush()
        rematerialize_recipe_spots(db, tournament, recipe)
        kept.add(recipe.id)

    for recipe in existing:
        if recipe.id in kept:
            continue
        for spot in list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.recipe_id == recipe.id)).all()
        ):
            db.delete(spot)
        db.delete(recipe)
    db.flush()


def recipe_clone_payload(recipe: BerthRecipe) -> dict:
    """Recipe fields for the next edition. No team ids."""
    return {
        "kind": recipe.kind,
        "edition": recipe.edition,
        "target_series_key": recipe.target_series_key,
        "source_stage_number": recipe.source_stage_number,
        "spots": recipe.spots,
        "playoff_mode": recipe.playoff_mode,
        "top_n": recipe.top_n,
        "wildcard_spots": recipe.wildcard_spots,
        "source_league_id": recipe.source_league_id,
        "notes": recipe.notes,
        "place_from": recipe.place_from,
        "place_to": recipe.place_to,
    }


def berth_recipe_payload(recipe: BerthRecipe) -> dict:
    """API shape for one recipe."""
    return {
        "id": recipe.id,
        "kind": recipe.kind,
        "label": recipe_label(recipe.kind),
        "edition": recipe.edition,
        "target_series_key": recipe.target_series_key,
        "source_stage_number": recipe.source_stage_number,
        "spots": recipe.spots,
        "playoff_mode": recipe.playoff_mode,
        "top_n": recipe.top_n,
        "wildcard_spots": recipe.wildcard_spots,
        "source_league_id": recipe.source_league_id,
        "notes": recipe.notes,
        "place_from": recipe.place_from,
        "place_to": recipe.place_to,
    }


def berth_recipe_payloads(db: Session, tournament_id: int) -> list[dict]:
    """Recipes authored on one tournament, in id order."""
    recipes = list(
        db.scalars(
            select(BerthRecipe)
            .where(BerthRecipe.source_tournament_id == tournament_id)
            .order_by(BerthRecipe.id)
        ).all()
    )
    return [berth_recipe_payload(recipe) for recipe in recipes]


def display_fill_state(spot: QualifierSpot) -> str:
    """in / pending / backfilled for the berth panel."""
    raw = (getattr(spot, "fill_state", None) or FILL_PENDING).strip() or FILL_PENDING
    if raw == FILL_BACKFILLED:
        return FILL_BACKFILLED
    if raw == FILL_IN:
        return FILL_IN
    if spot.assigned_team_id and (spot.status or "") == "confirmed":
        return FILL_IN
    return FILL_PENDING


def _spot_targets_gac(db: Session, spot: QualifierSpot) -> bool:
    """True when this berth is aimed at the GAC series."""
    from backend.postseason_seed import GAC_TOURNAMENT_ABBR, _is_gac_tournament

    key = (spot.target_series_key or "").strip().lower()
    if key in {"abbr:gac", "gac"} or key.endswith(":gac"):
        return True
    if spot.target_tournament_id is None:
        return False
    return _is_gac_tournament(db.get(Tournament, spot.target_tournament_id))


def league_table_gac_spots(db: Session, league_id: int) -> list[QualifierSpot]:
    """GAC table bids for a league that has no playoff tournament as the source."""
    rows = list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == int(league_id),
                QualifierSpot.source_tournament_id.is_(None),
                QualifierSpot.qualifier_type.in_(tuple(_LEAGUE_TABLE_GAC_TYPES)),
            )
        ).all()
    )
    return [spot for spot in rows if _spot_targets_gac(db, spot)]


def league_gac_table_berth_summary(db: Session, league_id: int) -> dict:
    """Edit League hydrate: whether this league sends table clubs to the GAC."""
    spots = league_table_gac_spots(db, league_id)
    if not spots:
        return {"enabled": False, "spots": 1}
    season_state = db.get(CurrentSeasonState, 1)
    season = int(season_state.season) if season_state is not None else None
    current = next((spot for spot in spots if season is not None and int(spot.target_season) == season), None)
    if current is not None:
        return {"enabled": True, "spots": max(1, int(current.spots or 1))}
    pending = [spot for spot in spots if spot.assigned_team_id is None]
    if not pending:
        return {"enabled": False, "spots": 1}
    chosen = max(pending, key=lambda spot: (int(spot.target_season), int(spot.id or 0)))
    return {"enabled": True, "spots": max(1, int(chosen.spots or 1))}


def apply_league_gac_table_berth(db: Session, league: League, config: dict | None) -> None:
    """Create or remove league-table GAC berths without requiring playoffs."""
    payload = config if isinstance(config, dict) else {}
    enabled = bool(payload.get("enabled"))
    spots_count = max(1, int(payload.get("spots") or 1))
    existing = league_table_gac_spots(db, league.id)
    if not enabled:
        for spot in existing:
            if spot.assigned_team_id is None:
                db.delete(spot)
        db.flush()
        return

    from backend.postseason_seed import _gac_for_season

    season_state = db.get(CurrentSeasonState, 1)
    season = int(season_state.season) if season_state is not None else int(payload.get("season") or 2000)
    gac = _gac_for_season(db, season)
    if gac is None:
        raise ValueError("No GAC tournament exists for this season. Create the GAC, then add the league table bid.")
    qualifier_type = "league_champion" if spots_count == 1 else "league_top_n"
    notes = f"{league.abbreviation or league.name} league table earns a GAC berth."
    current = next((spot for spot in existing if int(spot.target_season) == int(gac.season)), None)
    if current is None:
        db.add(
            QualifierSpot(
                target_season=int(gac.season),
                target_tournament_id=gac.id,
                target_series_key="abbr:gac",
                source_tournament_id=None,
                source_league_id=league.id,
                qualifier_type=qualifier_type,
                spots=spots_count,
                notes=notes,
                status="pending",
                fill_state=FILL_PENDING,
            )
        )
    else:
        type_changed = current.qualifier_type != qualifier_type
        current.target_tournament_id = gac.id
        current.target_series_key = "abbr:gac"
        current.qualifier_type = qualifier_type
        current.spots = spots_count
        if not current.notes:
            current.notes = notes
        if type_changed:
            current.assigned_team_id = None
            current.status = "pending"
            current.fill_state = FILL_PENDING
    db.flush()


def sync_league_table_gac_berths_onto_gac(db: Session, gac: Tournament) -> None:
    """Copy league-table GAC bids onto a new GAC edition."""
    templates: dict[int, QualifierSpot] = {}
    candidates = list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id.is_(None),
                QualifierSpot.qualifier_type.in_(tuple(_LEAGUE_TABLE_GAC_TYPES)),
            )
        ).all()
    )
    for spot in candidates:
        if spot.source_league_id is None or not _spot_targets_gac(db, spot):
            continue
        league_id = int(spot.source_league_id)
        previous = templates.get(league_id)
        if previous is None or int(spot.target_season) > int(previous.target_season):
            templates[league_id] = spot
    for league_id, template in templates.items():
        already = next(
            (
                spot
                for spot in candidates
                if int(spot.source_league_id or 0) == league_id and int(spot.target_season) == int(gac.season)
            ),
            None,
        )
        if already is not None:
            if already.target_tournament_id != gac.id:
                already.target_tournament_id = gac.id
            continue
        db.add(
            QualifierSpot(
                target_season=int(gac.season),
                target_tournament_id=gac.id,
                target_series_key="abbr:gac",
                source_tournament_id=None,
                source_league_id=league_id,
                qualifier_type=template.qualifier_type,
                spots=int(template.spots or 1),
                notes=template.notes,
                status="pending",
                fill_state=FILL_PENDING,
            )
        )
    db.flush()

