"""
FILE GUIDE — Baseball quality auto-adjust (SIM-269, SIM-292, SIM-305, SIM-321)
===============================================================================
Recipe ladder: eligible = highest rung whose recipe is true (career/history).
The commissioner adds a recipe (kind + knobs + rung), can turn a row off, and
can change the rung. Each offseason the total stored BQ (integer + partial +
neighbor leak) may rise by at most the Max climb knob. Never auto-drop.
Neighbor leak stays a growth knob, not a ladder row.

SIM-305 growth knobs default to Historic (slow): cap 1, leak 0.25, land borders
only, leak once per new rung, and only when a neighbor is at least two integer
tiers higher. Historic (rapid) keeps the old v2 pace. Modern already-split is
slower still. The offseason report stays a confirm gate: dry_run previews, and
only confirm writes.

Runs each offseason after relegation and before player development so new
prospects feel the updated stored BQ → effective quality → max_pot.
Talent blend itself stays on SIM-266 / SIM-286.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.bq_recipes import (
    EventRecord,
    LEGACY_EVENT_SPLITS,
    SeasonFact,
    ladder_kind_catalog,
    legacy_extra_params,
    params_for_add,
    recipe_label,
    recipe_met,
    threshold_for,
)
from backend.land_borders import land_neighbor_names
from backend.models import (
    Game,
    League,
    Nation,
    NationRating,
    Player,
    PlayerSkills,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    WorldMeta,
)
from backend.nation_quality import QUALITY_MAX, QUALITY_MIN, clamp_quality
from backend.team_scope import is_club_team, is_national_team
from backend.tournament_champions import tournament_champion_team
from backend.tournament_history import tournament_finishing_places

# Integer helper default. The offseason cap is the commissioner Max climb knob.
MAX_LEVEL_DELTA_PER_SEASON = 2

# Tournament field must be strictly larger than 7 teams (8+).
MIN_LARGE_FIELD_TEAMS = 8

# SIM-305 presets. Historic (slow) is the default for new saves.
PRESET_HISTORIC_SLOW = "historic_slow"
PRESET_HISTORIC_RAPID = "historic_rapid"
PRESET_MODERN = "modern"
PRESET_CUSTOM = "custom"

# Kept so older callers that say "historic" land on the new slow default.
SPREAD_HISTORIC = PRESET_HISTORIC_SLOW
SPREAD_MODERN = PRESET_MODERN

NEIGHBOR_LAND = "land"
NEIGHBOR_LAND_AND_LEAGUE = "land_and_league"
TRIGGER_NEW_RUNG_GAP2 = "new_rung_gap2"
TRIGGER_ANY_HIGHER = "any_higher"

# Knockout stages whose round index can mean quarterfinal / semi / final.
_KNOCKOUT_FORMATS = frozenset({"single_elim", "double_elim", "triple_elim"})

# Report group order. Event accomplishments are split NT / club (SIM-376).
REASON_ORDER = (
    "clubs",
    "large_field_top4_nt",
    "large_field_top4_club",
    "large_field_win_nt",
    "large_field_win_club",
    "prestige_8_9_top4_nt",
    "prestige_8_9_top4_club",
    "prestige_8_9_win_nt",
    "prestige_8_9_win_club",
    "prestige_10_top4_nt",
    "prestige_10_top4_club",
    "prestige_10_win_nt",
    "prestige_10_win_club",
    "international_win",
    "world_cup_quarterfinal",
    "professional_league",
    "national_team_elo",
    "neighbor",
)
REASON_LABELS = {
    "clubs": "Clubs",
    "large_field_top4_nt": "NT: Large-field top four",
    "large_field_top4_club": "Club: Large-field top four",
    "large_field_win_nt": "NT: Large-field win",
    "large_field_win_club": "Club: Large-field win",
    "prestige_8_9_top4_nt": "NT: Prestige 8–9 top four",
    "prestige_8_9_top4_club": "Club: Prestige 8–9 top four",
    "prestige_8_9_win_nt": "NT: Prestige 8–9 win",
    "prestige_8_9_win_club": "Club: Prestige 8–9 win",
    "prestige_10_top4_nt": "NT: Prestige 10 top four",
    "prestige_10_top4_club": "Club: Prestige 10 top four",
    "prestige_10_win_nt": "NT: Prestige 10 win",
    "prestige_10_win_club": "Club: Prestige 10 win",
    "international_win": "International wins",
    "world_cup_quarterfinal": "Reach last 8 at prestige ≥ 10",
    "professional_league": "Professional league founding",
    "national_team_elo": "National-team Elo",
    "neighbor": "Neighbor contagion",
}


@dataclass
class NationLadderFacts:
    """Career/history facts that unlock ladder rungs for one nation."""

    club_count: int = 0
    has_domestic_league: bool = False
    top4_large_field: bool = False
    win_large_field: bool = False
    top4_prestige_8_9: bool = False
    win_prestige_8_9: bool = False
    prestige_10_top4_count: int = 0
    prestige_10_win_count: int = 0
    intl_win_count: int = 0
    world_cup_quarterfinal: bool = False
    nt_elo: float = 0.0
    nt_elo_games: int = 0
    nt_elo_level: int = 0
    events: list[EventRecord] = field(default_factory=list)
    seasons: list[SeasonFact] = field(default_factory=list)
    founded: list[tuple[int, int]] = field(default_factory=list)
    hosted: list[int] = field(default_factory=list)
    intl_results: list[tuple[int | None, float | None]] = field(default_factory=list)
    roster_prestiges: list[int] = field(default_factory=list)
    # SIM-368: best current overall among this nation's NT + domestic-club nationals.
    max_player_overall: int = 0
    promotions: list[int] = field(default_factory=list)
    club_league_prestiges: list[int] = field(default_factory=list)


@dataclass
class NationBqSnapshot:
    nation_id: int
    name: str
    ai_update_bq: bool
    stored_quality: int
    facts: NationLadderFacts
    eligible_level: int = 0
    assigned_level: int = 0
    partial: float = 0.0
    previous_eligible: int = 0
    leaked_rungs: set[int] = field(default_factory=set)
    league_ids: set[int] = field(default_factory=set)


# SIM-488: the built-in / premade milestone pack is removed. The commissioner
# authors every ladder row. Rung 0 grants nothing. Neighbor leak is a growth
# knob, not a ladder row.
_LADDER_PATCH_RESERVED = frozenset({"add", "remove", "use_builtins"})
# Legacy storage key retained so old saves with ``_use_builtins`` still parse.
# SIM-488 removes the premade pack; custom rows no longer depend on this flag.
_USE_BUILTINS_KEY = "_use_builtins"

# Real winners-tree slots. Bare "R1" is not a bracket matchup.
_WINNERS_TREE_SLOT = re.compile(r"^(?:B\d+-)?(?:W-)?R\d+-M\d+$", re.IGNORECASE)
_OTHER_TREE_SLOT = re.compile(r"^(?:B\d+-)?(?:L\d?|GF)-", re.IGNORECASE)


def default_ladder() -> dict[str, int]:
    """There is no premade ladder; custom rows live in ``_extra``."""
    return {}


def _clamp_rung(value: object, default: int) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(0, min(QUALITY_MAX, number))


def normalize_ladder(raw: dict | None) -> dict[str, int]:
    """Legacy built-in rung maps are ignored safely.

    Old saves may still contain premade ids, ``_use_builtins`` and ``_disabled``.
    They are migration noise only: commissioner-authored ``_extra`` rows are
    resolved separately and never depend on a built-in catalog.
    """
    return {}


@dataclass(frozen=True)
class LadderMilestone:
    """One ladder row: a built-in recipe or a commissioner-added copy."""

    id: str
    kind: str
    threshold: int
    rung: int
    enabled: bool
    builtin: bool
    label: str
    elo_band: int = 0
    params: dict = field(default_factory=dict)


def _clean_extra(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    row_id = str(item.get("id") or "")
    if not row_id.startswith("extra_"):
        return None
    try:
        rung = int(item.get("rung"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if rung < 0 or rung > QUALITY_MAX:
        return None
    kind = str(item.get("kind") or "")
    params = item.get("params")
    if isinstance(params, dict) and kind in {
        "event_result",
        "clubs",
        "clubs_in_league",
        "found_league",
        "league_table",
        "elo",
        "host",
        "intl_wins",
        "players_on_rosters",
        "player_overall",
        "promotion",
        "consecutive",
    }:
        cleaned_params = dict(params)
    else:
        try:
            threshold = int(item.get("threshold") or 1)
        except (TypeError, ValueError):
            return None
        migrated = legacy_extra_params(kind, threshold)
        if migrated is None:
            return None
        kind, cleaned_params = migrated
    enabled = item.get("enabled")
    raw_band = item.get("elo_band")
    elo_band = int(raw_band) if isinstance(raw_band, int) and 0 < raw_band <= QUALITY_MAX else 0
    return {
        "id": row_id,
        "kind": kind,
        "params": cleaned_params,
        "rung": rung,
        "enabled": True if not isinstance(enabled, bool) else enabled,
        "elo_band": elo_band,
    }


def _milestone_from_parts(
    *,
    row_id: str,
    kind: str,
    params: dict,
    rung: int,
    enabled: bool,
    builtin: bool,
    label: str,
    elo_band: int = 0,
) -> LadderMilestone:
    stored = dict(params)
    return LadderMilestone(
        id=row_id,
        kind=kind,
        threshold=threshold_for(kind, stored),
        rung=rung,
        enabled=enabled,
        builtin=builtin,
        label=label,
        elo_band=elo_band,
        params=stored,
    )


def use_builtins_enabled(raw: dict | None = None) -> bool:
    """Legacy compatibility reader for old ``_use_builtins`` API consumers.

    SIM-488 removed the premade pack, so this flag no longer changes ladder
    resolution. ``None`` / non-dict stays off; an explicit ``_use_builtins``
    is echoed; legacy dicts without the key read as on.
    """
    if not isinstance(raw, dict):
        return False
    if _USE_BUILTINS_KEY in raw:
        return raw.get(_USE_BUILTINS_KEY) is True
    return True


def empty_world_ladder() -> dict:
    """A fresh ladder: no premade rows, no custom rows."""
    return {_USE_BUILTINS_KEY: False}


def resolve_rows(raw: dict | list | None = None) -> list[LadderMilestone]:
    """Commissioner-authored ``_extra`` rows only (SIM-488).

    Legacy built-in rung maps, ``_use_builtins``, and ``_disabled`` are ignored.
    A list of public row dicts or ``LadderMilestone`` objects is accepted for
    pure evaluation tests.
    """
    if isinstance(raw, list):
        rows: list[LadderMilestone] = []
        for item in raw:
            if isinstance(item, LadderMilestone):
                rows.append(item)
            elif isinstance(item, dict):
                rows.append(_milestone_from_public(item))
        return rows
    # SIM-488: no premade catalog. Only commissioner-authored ``_extra`` rows.
    # Legacy ``_use_builtins`` / ``_disabled`` / builtin rung ids are ignored.
    extras: list[dict] = []
    if isinstance(raw, dict):
        raw_extra = raw.get("_extra")
        if isinstance(raw_extra, list):
            seen: set[str] = set()
            for item in raw_extra:
                cleaned = _clean_extra(item)
                if cleaned is None or cleaned["id"] in seen:
                    continue
                seen.add(str(cleaned["id"]))
                extras.append(cleaned)
    rows: list[LadderMilestone] = []
    for extra in extras:
        params = dict(extra["params"])
        kind = str(extra["kind"])
        rows.append(
            _milestone_from_parts(
                row_id=str(extra["id"]),
                kind=kind,
                params=params,
                rung=int(extra["rung"]),
                enabled=bool(extra["enabled"]),
                builtin=False,
                label=recipe_label(kind, params),
                elo_band=int(extra.get("elo_band") or 0),
            )
        )
    return rows


def _milestone_from_public(item: dict) -> LadderMilestone:
    """Rehydrate a custom row (SIM-488: the premade pack is gone)."""
    row_id = str(item.get("key") or item.get("id") or "")
    kind = str(item.get("kind") or "clubs")
    params = dict(item["params"]) if isinstance(item.get("params"), dict) else {}
    if not params:
        migrated = legacy_extra_params(kind, int(item.get("threshold") or 1))
        if migrated is not None:
            kind, params = migrated
    label = str(item.get("label") or recipe_label(kind, params))
    enabled = True if "enabled" not in item else bool(item.get("enabled"))
    raw_band = item.get("elo_band")
    elo_band = int(raw_band) if isinstance(raw_band, int) and 0 < raw_band <= QUALITY_MAX else 0
    return _milestone_from_parts(
        row_id=row_id or f"extra_{uuid.uuid4().hex[:8]}",
        kind=kind,
        params=params,
        rung=_clamp_rung(item.get("rung"), 0),
        enabled=enabled,
        builtin=False,
        label=label,
        elo_band=elo_band,
    )


def ladder_field_rows(raw: dict | list | None = None) -> list[dict[str, object]]:
    """Custom ladder rows for the commissioner panel, with off switches."""
    return [
        {
            "key": row.id,
            "label": row.label,
            "rung": row.rung,
            "enabled": row.enabled,
            "builtin": row.builtin,
            "kind": row.kind,
            "threshold": row.threshold,
            "params": dict(row.params),
        }
        for row in resolve_rows(raw)
    ]


def _row_met(facts: NationLadderFacts, row: LadderMilestone) -> bool:
    return recipe_met(facts, row.kind, row.params, elo_band=row.elo_band)


def eligible_level_from_facts(
    facts: NationLadderFacts,
    ladder: dict | list | None = None,
    *,
    rows: list | None = None,
) -> int:
    """
    Highest ladder rung unlocked by either-clause criteria.

    A nation that meets several recipes takes the highest granted rung.
    Lower rungs are not required when a higher one is met. A row that is off
    does not grant its rung. Added rows count the same way as the built-in list.
    """
    resolved = resolve_rows(rows if rows is not None else ladder)
    levels = [0]
    for row in resolved:
        if not row.enabled or row.rung <= 0:
            continue
        if _row_met(facts, row):
            levels.append(row.rung)
    return clamp_quality(max(levels))


def elo_ladder_level(rating: float, games_played: int) -> int:
    """Map national-team Elo onto a ladder rung. Untouched 1500 ratings do not count."""
    if int(games_played or 0) <= 0:
        return 0
    value = float(rating or 0.0)
    if value >= 2100:
        return 6
    if value >= 2000:
        return 5
    if value >= 1900:
        return 4
    if value >= 1800:
        return 3
    if value >= 1700:
        return 2
    if value >= 1600:
        return 1
    return 0


@dataclass(frozen=True)
class BqGrowth:
    """Commissioner knobs for one offseason of stored baseball quality."""

    preset: str
    max_climb: float
    neighbor_leak: float
    neighbor_sources: str
    leak_trigger: str
    leak_once: bool

    @property
    def label(self) -> str:
        if self.preset == PRESET_CUSTOM:
            return "Custom"
        return _PRESET_LABELS.get(self.preset, "Historic (slow)")


_PRESET_SPECS: dict[str, dict[str, object]] = {
    PRESET_HISTORIC_SLOW: {
        "label": "Historic (slow)",
        "max_climb": 1.0,
        "neighbor_leak": 0.25,
        "neighbor_sources": NEIGHBOR_LAND,
        "leak_trigger": TRIGGER_NEW_RUNG_GAP2,
        "leak_once": True,
    },
    PRESET_HISTORIC_RAPID: {
        "label": "Historic (rapid)",
        "max_climb": 2.0,
        "neighbor_leak": 0.5,
        "neighbor_sources": NEIGHBOR_LAND_AND_LEAGUE,
        "leak_trigger": TRIGGER_ANY_HIGHER,
        "leak_once": False,
    },
    PRESET_MODERN: {
        "label": "Modern already-split",
        "max_climb": 1.0,
        "neighbor_leak": 0.1,
        "neighbor_sources": NEIGHBOR_LAND,
        "leak_trigger": TRIGGER_NEW_RUNG_GAP2,
        "leak_once": True,
    },
}
_PRESET_LABELS = {key: str(spec["label"]) for key, spec in _PRESET_SPECS.items()}


def _ensure_world_meta(db: Session) -> WorldMeta:
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    return meta


def _read_knob(value: object, default: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number < 0 or number > float(QUALITY_MAX):
        return default
    return round(number, 2)


def _knob_number(value: object, *, name: str) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number from 0 to {QUALITY_MAX}.") from exc
    if number < 0 or number > float(QUALITY_MAX):
        raise ValueError(f"{name} must be a number from 0 to {QUALITY_MAX}.")
    return round(number, 2)


def normalize_preset(raw: str | None) -> str:
    """Map a preset name onto historic_slow, historic_rapid, or modern."""
    value = (raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    if value in {PRESET_HISTORIC_RAPID, "historic_fast", "rapid", "v2"}:
        return PRESET_HISTORIC_RAPID
    if value in {PRESET_MODERN, "modern_already_split", "modern_alreadysplit"}:
        return PRESET_MODERN
    if value in {PRESET_HISTORIC_SLOW, "historic", "historic_spread", "slow", ""}:
        return PRESET_HISTORIC_SLOW
    if value == PRESET_CUSTOM:
        return PRESET_CUSTOM
    raise ValueError('BQ growth preset must be "historic_slow", "historic_rapid", or "modern".')


def preset_growth(preset: str) -> BqGrowth:
    key = normalize_preset(preset)
    if key == PRESET_CUSTOM:
        key = PRESET_HISTORIC_SLOW
    spec = _PRESET_SPECS[key]
    return BqGrowth(
        preset=key,
        max_climb=float(spec["max_climb"]),
        neighbor_leak=float(spec["neighbor_leak"]),
        neighbor_sources=str(spec["neighbor_sources"]),
        leak_trigger=str(spec["leak_trigger"]),
        leak_once=bool(spec["leak_once"]),
    )


def _growth_matches(growth: BqGrowth, preset: str) -> bool:
    spec = preset_growth(preset)
    return (
        abs(growth.max_climb - spec.max_climb) < 1e-9
        and abs(growth.neighbor_leak - spec.neighbor_leak) < 1e-9
        and growth.neighbor_sources == spec.neighbor_sources
        and growth.leak_trigger == spec.leak_trigger
        and growth.leak_once == spec.leak_once
    )


def growth_with_preset_name(growth: BqGrowth) -> BqGrowth:
    for preset in (PRESET_HISTORIC_SLOW, PRESET_HISTORIC_RAPID, PRESET_MODERN):
        if _growth_matches(growth, preset):
            return BqGrowth(
                preset=preset,
                max_climb=growth.max_climb,
                neighbor_leak=growth.neighbor_leak,
                neighbor_sources=growth.neighbor_sources,
                leak_trigger=growth.leak_trigger,
                leak_once=growth.leak_once,
            )
    return BqGrowth(
        preset=PRESET_CUSTOM,
        max_climb=growth.max_climb,
        neighbor_leak=growth.neighbor_leak,
        neighbor_sources=growth.neighbor_sources,
        leak_trigger=growth.leak_trigger,
        leak_once=growth.leak_once,
    )


def growth_from_mapping(raw: dict | None, *, fallback: str = PRESET_HISTORIC_SLOW) -> BqGrowth:
    """Build knobs from stored JSON. Missing keys use the fallback preset."""
    try:
        base = preset_growth(fallback)
    except ValueError:
        base = preset_growth(PRESET_HISTORIC_SLOW)
    if not isinstance(raw, dict) or not raw:
        return base
    sources = raw.get("neighbor_sources", base.neighbor_sources)
    trigger = raw.get("leak_trigger", base.leak_trigger)
    if sources not in {NEIGHBOR_LAND, NEIGHBOR_LAND_AND_LEAGUE}:
        sources = base.neighbor_sources
    if trigger not in {TRIGGER_NEW_RUNG_GAP2, TRIGGER_ANY_HIGHER}:
        trigger = base.leak_trigger
    leak_once = raw.get("leak_once", base.leak_once)
    growth = BqGrowth(
        preset=PRESET_CUSTOM,
        max_climb=_read_knob(raw.get("max_climb"), base.max_climb) if "max_climb" in raw else base.max_climb,
        neighbor_leak=_read_knob(raw.get("neighbor_leak"), base.neighbor_leak)
        if "neighbor_leak" in raw
        else base.neighbor_leak,
        neighbor_sources=str(sources),
        leak_trigger=str(trigger),
        leak_once=bool(leak_once),
    )
    return growth_with_preset_name(growth)


def growth_to_dict(growth: BqGrowth) -> dict[str, object]:
    return {
        "preset": growth.preset,
        "label": growth.label,
        "max_climb": growth.max_climb,
        "neighbor_leak": growth.neighbor_leak,
        "neighbor_sources": growth.neighbor_sources,
        "leak_trigger": growth.leak_trigger,
        "leak_once": growth.leak_once,
        "presets": [
            {"id": key, "label": spec["label"]}
            for key, spec in _PRESET_SPECS.items()
        ],
    }


def _fallback_preset_from_mode(raw: str | None) -> str:
    value = (raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    if value in {PRESET_HISTORIC_RAPID, "historic_fast", "rapid"}:
        return PRESET_HISTORIC_RAPID
    if value in {PRESET_MODERN, "modern_already_split"}:
        return PRESET_MODERN
    if value == PRESET_CUSTOM:
        return PRESET_HISTORIC_SLOW
    return PRESET_HISTORIC_SLOW


def get_bq_growth(db: Session) -> BqGrowth:
    """Stored knobs, or Historic (slow) when the world has not set them."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return preset_growth(PRESET_HISTORIC_SLOW)
    stored = getattr(meta, "bq_growth", None)
    if isinstance(stored, dict) and stored:
        return growth_from_mapping(stored, fallback=_fallback_preset_from_mode(getattr(meta, "bq_spread_mode", None)))
    return preset_growth(_fallback_preset_from_mode(getattr(meta, "bq_spread_mode", None)))


def _write_growth(db: Session, growth: BqGrowth) -> BqGrowth:
    named = growth_with_preset_name(growth)
    meta = _ensure_world_meta(db)
    meta.bq_spread_mode = named.preset if named.preset != PRESET_CUSTOM else PRESET_CUSTOM
    meta.bq_growth = {
        "preset": named.preset,
        "max_climb": named.max_climb,
        "neighbor_leak": named.neighbor_leak,
        "neighbor_sources": named.neighbor_sources,
        "leak_trigger": named.leak_trigger,
        "leak_once": named.leak_once,
    }
    db.flush()
    return named


def set_bq_growth_preset(db: Session, preset: str) -> BqGrowth:
    """Fill every knob from a preset. The commissioner can still edit afterward."""
    return _write_growth(db, preset_growth(preset))


def update_bq_growth(db: Session, patch: dict) -> BqGrowth:
    """Change individual knobs. Values that match a preset take that preset's name."""
    if not isinstance(patch, dict):
        raise ValueError("BQ growth must be an object of knobs.")
    current = get_bq_growth(db)
    sources = patch.get("neighbor_sources", current.neighbor_sources)
    trigger = patch.get("leak_trigger", current.leak_trigger)
    if "neighbor_sources" in patch and sources not in {NEIGHBOR_LAND, NEIGHBOR_LAND_AND_LEAGUE}:
        raise ValueError('Neighbor sources must be "land" or "land_and_league".')
    if "leak_trigger" in patch and trigger not in {TRIGGER_NEW_RUNG_GAP2, TRIGGER_ANY_HIGHER}:
        raise ValueError('Leak trigger must be "new_rung_gap2" or "any_higher".')
    growth = BqGrowth(
        preset=PRESET_CUSTOM,
        max_climb=_knob_number(patch["max_climb"], name="Max climb") if "max_climb" in patch else current.max_climb,
        neighbor_leak=_knob_number(patch["neighbor_leak"], name="Neighbor leak")
        if "neighbor_leak" in patch
        else current.neighbor_leak,
        neighbor_sources=str(sources),
        leak_trigger=str(trigger),
        leak_once=bool(patch["leak_once"]) if "leak_once" in patch else current.leak_once,
    )
    return _write_growth(db, growth)


def get_bq_ladder(db: Session) -> dict[str, int]:
    meta = db.get(WorldMeta, 1)
    raw = getattr(meta, "bq_ladder", None) if meta is not None else None
    return normalize_ladder(raw if isinstance(raw, dict) else None)


def _parse_rung(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} rung must be a whole number from 0 to {QUALITY_MAX}.")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"{label} rung must be a whole number from 0 to {QUALITY_MAX}.")
        value = int(value)
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"-?\d+", text):
            raise ValueError(f"{label} rung must be a whole number from 0 to {QUALITY_MAX}.")
        value = int(text)
    if not isinstance(value, int) or value < 0 or value > QUALITY_MAX:
        raise ValueError(f"{label} rung must be a whole number from 0 to {QUALITY_MAX}.")
    return value


def _apply_row_patch(value: object, *, label: str, rung: int, enabled: bool) -> tuple[int, bool]:
    if isinstance(value, dict):
        next_rung = rung
        next_enabled = enabled
        if "rung" in value:
            next_rung = _parse_rung(value.get("rung"), label)
        if "enabled" in value:
            flag = value.get("enabled")
            if not isinstance(flag, bool):
                raise ValueError(f"Turn {label} on or off with the checkbox.")
            next_enabled = flag
        if "rung" not in value and "enabled" not in value:
            raise ValueError(f"{label} needs a rung or an on/off value.")
        return next_rung, next_enabled
    return _parse_rung(value, label), enabled


def _pack_ladder(rows: list[LadderMilestone], *, use_builtins: bool) -> dict:
    document: dict[str, object] = {row.id: row.rung for row in rows if row.builtin}
    document[_USE_BUILTINS_KEY] = bool(use_builtins)
    disabled = sorted(row.id for row in rows if row.builtin and not row.enabled)
    extras = [
        {
            "id": row.id,
            "kind": row.kind,
            "params": dict(row.params),
            "threshold": row.threshold,
            "rung": row.rung,
            "enabled": row.enabled,
        }
        for row in rows
        if not row.builtin
    ]
    # When the master opt-in is off, builtins are gated in resolve_rows; still
    # SIM-488: never invent builtin rows or pack them into ``_disabled``.
    # A lone custom row must not create a hidden premade on/off side effect.
    if disabled:
        document["_disabled"] = disabled
    if extras:
        document["_extra"] = extras
    return document


def _new_extra_row(payload: object) -> LadderMilestone:
    """Append a commissioner extra; same kind+params as an existing row is allowed (SIM-414)."""
    if not isinstance(payload, dict):
        raise ValueError("A new milestone needs a kind and a rung.")
    kind, params, label = params_for_add(payload)
    rung = _parse_rung(payload.get("rung"), label)
    return _milestone_from_parts(
        row_id=f"extra_{uuid.uuid4().hex[:8]}",
        kind=kind,
        params=params,
        rung=rung,
        enabled=True,
        builtin=False,
        label=label,
    )


def _patch_targets(key: str, rows: list[LadderMilestone]) -> list[int]:
    """Resolve a patch key to row indexes; legacy bare event ids hit both twins."""
    if key in LEGACY_EVENT_SPLITS:
        twin_ids = set(LEGACY_EVENT_SPLITS[key])
        return [pos for pos, row in enumerate(rows) if row.id in twin_ids]
    index = next((pos for pos, row in enumerate(rows) if row.id == key), None)
    return [] if index is None else [index]


def update_bq_ladder(db: Session, patch: dict) -> dict[str, int]:
    """Set a rung, turn a row on or off, add a milestone, or remove an added one."""
    if not isinstance(patch, dict) or not patch:
        raise ValueError("Milestone ladder needs at least one achievement rung.")
    meta = _ensure_world_meta(db)
    raw = meta.bq_ladder if isinstance(meta.bq_ladder, dict) else None
    use_builtins = use_builtins_enabled(raw)
    rows = resolve_rows(raw if raw is not None else empty_world_ladder())
    if "use_builtins" in patch:
        flag = patch.get("use_builtins")
        if not isinstance(flag, bool):
            raise ValueError("Use built-in milestones with a true or false value.")
        use_builtins = flag
        next_rows: list[LadderMilestone] = []
        for current in rows:
            if not current.builtin:
                next_rows.append(current)
                continue
            next_rows.append(
                _milestone_from_parts(
                    row_id=current.id,
                    kind=current.kind,
                    params=dict(current.params),
                    rung=current.rung,
                    enabled=use_builtins,
                    builtin=True,
                    label=current.label,
                    elo_band=current.elo_band,
                )
            )
        rows = next_rows
    if "remove" in patch:
        remove_id = str(patch.get("remove") or "").strip()
        target = next((row for row in rows if row.id == remove_id), None)
        if target is None:
            raise ValueError("That milestone is not on the ladder.")
        if target.builtin:
            raise ValueError("Built-in milestones stay on the ladder. Uncheck the row to turn one off.")
        rows = [row for row in rows if row.id != remove_id]
    for key, value in patch.items():
        if key in _LADDER_PATCH_RESERVED:
            continue
        indexes = _patch_targets(key, rows)
        if not indexes:
            raise ValueError(f"Unknown milestone: {key}.")
        for index in indexes:
            current = rows[index]
            rung, enabled = _apply_row_patch(
                value, label=current.label, rung=current.rung, enabled=current.enabled
            )
            if current.builtin and enabled and not use_builtins:
                # Turning a builtin on implies the master opt-in.
                use_builtins = True
            rows[index] = _milestone_from_parts(
                row_id=current.id,
                kind=current.kind,
                params=dict(current.params),
                rung=rung,
                enabled=enabled,
                builtin=current.builtin,
                label=current.label,
                elo_band=current.elo_band,
            )
    if "add" in patch:
        rows.append(_new_extra_row(patch.get("add")))
    meta.bq_ladder = _pack_ladder(rows, use_builtins=use_builtins)
    db.flush()
    return {row.id: row.rung for row in rows if row.builtin}


def normalize_spread_mode(raw: str | None) -> str:
    """Preset id. Blank or unknown historic names stay on Historic (slow)."""
    try:
        return normalize_preset(raw)
    except ValueError:
        return PRESET_HISTORIC_SLOW


def spread_label(mode: str | None) -> str:
    try:
        return preset_growth(mode or PRESET_HISTORIC_SLOW).label
    except ValueError:
        return _PRESET_LABELS[PRESET_HISTORIC_SLOW]


def contagion_step_for_mode(mode: str | None) -> float:
    try:
        return preset_growth(mode or PRESET_HISTORIC_SLOW).neighbor_leak
    except ValueError:
        return preset_growth(PRESET_HISTORIC_SLOW).neighbor_leak


def get_bq_spread_mode(db: Session) -> str:
    """Preset id currently stored (historic_slow when the world has not chosen)."""
    return get_bq_growth(db).preset


def set_bq_spread_mode(db: Session, mode: str) -> str:
    """Persist a growth preset. Rejects anything other than the three presets."""
    growth = set_bq_growth_preset(db, mode)
    return growth.preset


def format_stored_bq(integer: int, partial: float) -> str:
    """Render stored BQ, keeping a fraction when neighbor leak has banked one."""
    total = float(clamp_quality(integer)) + max(0.0, float(partial or 0.0))
    if total >= float(QUALITY_MAX):
        return str(QUALITY_MAX)
    if abs(total - round(total)) < 1e-6:
        return str(int(round(total)))
    text = f"{total:.2f}".rstrip("0").rstrip(".")
    return text


def project_stored_bq(
    current: int,
    partial: float,
    eligible: int,
    contagion: float,
    *,
    max_climb: float = 1.0,
) -> tuple[int, float, float, float]:
    """
    Move stored BQ toward the eligible rung, then add leak, without passing Max climb.

    The cap covers the whole stored change (integer, banked partial, and leak).
    Leak cannot ride on a climb that already used the full cap.
    Returns new integer, new partial, milestone gain, and leak actually applied.
    """
    current = clamp_quality(current)
    banked = max(0.0, float(partial or 0.0))
    if banked >= 1.0:
        current = clamp_quality(current + int(banked))
        banked -= int(banked)
    stored = float(current) + banked
    cap = max(0.0, float(max_climb))
    gap = max(0.0, float(clamp_quality(eligible)) - stored)
    milestone_gain = min(gap, cap)
    room = cap - milestone_gain
    if room <= 1e-9:
        applied = 0.0
    else:
        applied = min(max(0.0, float(contagion or 0.0)), room)
    new_stored = min(float(QUALITY_MAX), stored + milestone_gain + applied)
    new_stored = max(stored, new_stored)
    new_int = min(QUALITY_MAX, int(new_stored))
    new_partial = 0.0 if new_int >= QUALITY_MAX else max(0.0, new_stored - float(new_int))
    if new_partial < 1e-9:
        new_partial = 0.0
    return new_int, new_partial, milestone_gain, applied


def apply_level_delta(current: int, target: int, max_delta: int = MAX_LEVEL_DELTA_PER_SEASON) -> int:
    """
    Climb toward eligible level by at most ``max_delta``; never auto-drop.
    """
    current = clamp_quality(current)
    target = clamp_quality(target)
    step = max(0, int(max_delta))
    if target <= current:
        return current
    return min(target, current + step)


def tournament_field_size(db: Session, tournament: Tournament) -> int:
    """Unique participating teams; fall back to entry_config team_count when larger."""
    unique_teams = {
        int(entry.team_id)
        for entry in db.scalars(
            select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)
        ).all()
        if entry.team_id is not None
    }
    config_count = 0
    config = tournament.entry_config if isinstance(tournament.entry_config, dict) else {}
    raw = config.get("team_count")
    if raw is not None:
        try:
            config_count = int(raw)
        except (TypeError, ValueError):
            config_count = 0
    return max(len(unique_teams), config_count)


def _is_international_result(tournament: Tournament) -> bool:
    kind = (tournament.type or "").strip().lower()
    source = (tournament.team_source or "").strip().lower()
    return kind == "international" or source == "national"


def _is_winners_tree_slot(slot: str | None) -> bool:
    """True for a winners-bracket matchup. Losers, grand final, and bare round tags are not."""
    raw = (slot or "").strip()
    if not raw or _OTHER_TREE_SLOT.match(raw):
        return False
    return _WINNERS_TREE_SLOT.match(raw) is not None


def _team_ids_in_game(game: TournamentGame) -> set[int]:
    teams: set[int] = set()
    if game.home_team_id is not None:
        teams.add(int(game.home_team_id))
    if game.away_team_id is not None:
        teams.add(int(game.away_team_id))
    return teams


def _reached_exact_by_team(db: Session, tournament: Tournament) -> dict[int, set[int]]:
    """Remaining-field sizes each team reached on the final stage's winners tree.

    Last 8 means a round whose winners-tree field is exactly 8 teams. Pools and
    earlier stages do not count. A losers bracket does not count. A two-team
    series never has a field of 8, so it does not count as last 8.
    """
    stages = list(
        db.scalars(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)).all()
    )
    if not stages:
        return {}
    last = max(stages, key=lambda stage: int(stage.stage_number or 0))
    if (last.format or "") not in _KNOCKOUT_FORMATS:
        return {}
    games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == last.id)).all())
    winners = [game for game in games if _is_winners_tree_slot(game.bracket_slot)]
    if not winners:
        return {}
    rounds: dict[int, set[int]] = defaultdict(set)
    for game in winners:
        rounds[int(game.round_number or 1)] |= _team_ids_in_game(game)
    field_by_round = {rnd: teams for rnd, teams in rounds.items() if teams}
    reached: dict[int, set[int]] = defaultdict(set)
    for rnd, teams in field_by_round.items():
        size = len(teams)
        still_in: set[int] = set()
        for later, later_teams in field_by_round.items():
            if later >= rnd:
                still_in |= later_teams
        for team_id in still_in:
            reached[team_id].add(size)
    return reached


def _final_opponent_id(db: Session, tournament: Tournament, champion_id: int) -> int | None:
    """The other team in the champion's last winners-tree game, if one is stored."""
    stages = list(
        db.scalars(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)).all()
    )
    if not stages:
        return None
    last = max(stages, key=lambda stage: int(stage.stage_number or 0))
    games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == last.id)).all())
    winners = [game for game in games if _is_winners_tree_slot(game.bracket_slot)]
    involving = [game for game in winners if champion_id in _team_ids_in_game(game)]
    if not involving:
        return None
    final_game = max(involving, key=lambda game: int(game.round_number or 1))
    others = _team_ids_in_game(final_game) - {champion_id}
    if len(others) != 1:
        return None
    return next(iter(others))


def _source_prefix(source: str) -> str:
    if source == "club":
        return "Club"
    return "NT"


def _event_sources(facts: NationLadderFacts, predicate) -> set[str]:
    """Which team_source values have a matching event; boolean facts count as NT."""
    events = list(facts.events or [])
    if events:
        return {str(event.team_source) for event in events if predicate(event) and event.team_source in {"nt", "club"}}
    return set()


def _youth_event(event: EventRecord) -> bool:
    return (event.age_band or "").strip().lower() in {"u18", "u21"}


def _reason_row_enabled(row_id: str, enabled_ids: set[str] | None) -> bool:
    if enabled_ids is None:
        return True
    return row_id in enabled_ids


def _enabled_reason_ids(ladder: dict | list | None) -> set[str] | None:
    """When a ladder is supplied, only report reasons tied to enabled rows."""
    if ladder is None:
        return None
    enabled: set[str] = set()
    kind_enabled: set[str] = set()
    for row in resolve_rows(ladder):
        if not row.enabled or row.rung <= 0:
            continue
        enabled.add(row.id)
        kind_enabled.add(row.kind)
    # Aggregate report keys that are not one-to-one with a built-in id.
    if any(row_id.startswith("clubs_") for row_id in enabled) or "clubs" in kind_enabled:
        enabled.add("clubs")
    if "intl_wins" in kind_enabled or "intl_win" in enabled:
        enabled.add("international_win")
    if "found_league" in enabled or "found_league" in kind_enabled:
        enabled.add("professional_league")
    if "elo" in kind_enabled or any(row_id.startswith("elo_") for row_id in enabled):
        enabled.add("national_team_elo")
    return enabled


def milestone_reasons(
    facts: NationLadderFacts,
    ladder: dict | list | None = None,
) -> list[dict[str, str]]:
    """Human-readable ladder reasons that are currently true, in report order.

    Event accomplishments name the team source (NT vs club). When ``ladder`` is
    passed, disabled recipes are omitted from the report.
    """
    enabled_ids = _enabled_reason_ids(ladder)
    rows: list[tuple[str, str]] = []

    def _add(key: str, detail: str) -> None:
        if _reason_row_enabled(key, enabled_ids):
            rows.append((key, detail))

    if facts.club_count >= 1:
        noun = "club" if facts.club_count == 1 else "clubs"
        _add("clubs", f"{facts.club_count} {noun}")

    top4_large = _event_sources(
        facts,
        lambda event: (
            not _youth_event(event)
            and event.place is not None
            and int(event.place) <= 4
            and int(event.field_size) >= MIN_LARGE_FIELD_TEAMS
        ),
    )
    if not top4_large and facts.top4_large_field:
        top4_large = {"nt"}
    for source in sorted(top4_large, key=lambda item: 0 if item == "nt" else 1):
        _add(
            f"large_field_top4_{source}",
            f"{_source_prefix(source)}: Top four in an 8+ team tournament",
        )

    win_large = _event_sources(
        facts,
        lambda event: (
            not _youth_event(event)
            and event.place == 1
            and int(event.field_size) >= MIN_LARGE_FIELD_TEAMS
        ),
    )
    if not win_large and facts.win_large_field:
        win_large = {"nt"}
    for source in sorted(win_large, key=lambda item: 0 if item == "nt" else 1):
        _add(
            f"large_field_win_{source}",
            f"{_source_prefix(source)}: Won an 8+ team tournament",
        )

    top4_89 = _event_sources(
        facts,
        lambda event: (
            not _youth_event(event)
            and event.place is not None
            and int(event.place) <= 4
            and int(event.prestige) in (8, 9)
        ),
    )
    if not top4_89 and facts.top4_prestige_8_9:
        top4_89 = {"nt"}
    for source in sorted(top4_89, key=lambda item: 0 if item == "nt" else 1):
        _add(
            f"prestige_8_9_top4_{source}",
            f"{_source_prefix(source)}: Top four at prestige 8–9",
        )

    win_89 = _event_sources(
        facts,
        lambda event: (
            not _youth_event(event) and event.place == 1 and int(event.prestige) in (8, 9)
        ),
    )
    if not win_89 and facts.win_prestige_8_9:
        win_89 = {"nt"}
    for source in sorted(win_89, key=lambda item: 0 if item == "nt" else 1):
        _add(
            f"prestige_8_9_win_{source}",
            f"{_source_prefix(source)}: Won a prestige 8–9 tournament",
        )

    top4_10_by_source: dict[str, int] = {}
    for event in facts.events or []:
        if _youth_event(event):
            continue
        if event.place is not None and int(event.place) <= 4 and int(event.prestige) == 10:
            if event.team_source in {"nt", "club"}:
                top4_10_by_source[event.team_source] = top4_10_by_source.get(event.team_source, 0) + 1
    if not top4_10_by_source and facts.prestige_10_top4_count:
        top4_10_by_source["nt"] = int(facts.prestige_10_top4_count)
    for source in sorted(top4_10_by_source, key=lambda item: 0 if item == "nt" else 1):
        count = top4_10_by_source[source]
        _add(
            f"prestige_10_top4_{source}",
            f"{_source_prefix(source)}: {count} prestige-10 top four",
        )

    win_10_by_source: dict[str, int] = {}
    for event in facts.events or []:
        if _youth_event(event):
            continue
        if event.place == 1 and int(event.prestige) == 10:
            if event.team_source in {"nt", "club"}:
                win_10_by_source[event.team_source] = win_10_by_source.get(event.team_source, 0) + 1
    if not win_10_by_source and facts.prestige_10_win_count:
        win_10_by_source["nt"] = int(facts.prestige_10_win_count)
    for source in sorted(win_10_by_source, key=lambda item: 0 if item == "nt" else 1):
        count = win_10_by_source[source]
        noun = "win" if count == 1 else "wins"
        _add(
            f"prestige_10_win_{source}",
            f"{_source_prefix(source)}: {count} prestige-10 {noun}",
        )

    if facts.intl_win_count:
        noun = "win" if facts.intl_win_count == 1 else "wins"
        _add("international_win", f"{facts.intl_win_count} international {noun}")
    if facts.world_cup_quarterfinal:
        _add("world_cup_quarterfinal", "Reached last 8 at prestige ≥ 10")
    if facts.has_domestic_league:
        _add("professional_league", "Professional league founded")
    if facts.nt_elo_level:
        _add("national_team_elo", f"National-team Elo {facts.nt_elo:.0f}")

    # Commissioner-added recipes: name them so dry-run / confirm attributes the climb.
    # Skip rows already represented by an aggregate reason (e.g. clubs,
    # international win, found league, national-team Elo) to avoid duplicates.
    if ladder is not None:
        represented_kinds = {
            "clubs",
            "intl_wins",
            "found_league",
            "elo",
        }
        for row in resolve_rows(ladder):
            if row.builtin or not row.enabled or row.rung <= 0:
                continue
            if row.kind in represented_kinds:
                continue
            if _row_met(facts, row):
                rows.append((row.id, row.label))

    order = {key: index for index, key in enumerate(REASON_ORDER)}
    rows.sort(key=lambda item: order.get(item[0], 99))
    return [{"key": key, "detail": detail} for key, detail in rows]


def _nation_id_for_club(team: Team, by_name: dict[str, int], by_abbr: dict[str, int] | None = None) -> int | None:
    if not is_club_team(team):
        return None
    country = (team.country or "").strip()
    if not country:
        return None
    nid = by_name.get(country.lower())
    if nid is not None:
        return nid
    if by_abbr:
        return by_abbr.get(country.upper())
    return None


def _nation_id_for_any_team(
    team: Team,
    by_name: dict[str, int],
    national_ids: dict[int, int],
    by_abbr: dict[str, int] | None = None,
) -> int | None:
    if is_national_team(team):
        return national_ids.get(team.id) or by_name.get((team.name or "").strip().lower())
    return _nation_id_for_club(team, by_name, by_abbr)


def _leaked_rung_set(raw: object) -> set[int]:
    if not isinstance(raw, list):
        return set()
    rungs: set[int] = set()
    for item in raw:
        try:
            rungs.add(int(item))
        except (TypeError, ValueError):
            continue
    return rungs


def collect_nation_ladder(db: Session, ladder: dict | list | None = None) -> list[NationBqSnapshot]:
    """Scan world state into per-nation ladder facts and eligible levels."""
    if ladder is None:
        meta = db.get(WorldMeta, 1)
        stored = getattr(meta, "bq_ladder", None) if meta is not None else None
        resolved_rows = resolve_rows(
            stored if isinstance(stored, dict) else empty_world_ladder()
        )
    else:
        resolved_rows = resolve_rows(ladder)
    nations = list(db.scalars(select(Nation).order_by(Nation.id)).all())
    by_name = {n.name.strip().lower(): n.id for n in nations}
    by_abbr = {
        (n.abbreviation or "").strip().upper(): n.id
        for n in nations
        if (n.abbreviation or "").strip()
    }
    facts_by_nation: dict[int, NationLadderFacts] = {n.id: NationLadderFacts() for n in nations}
    snapshots = {
        n.id: NationBqSnapshot(
            nation_id=n.id,
            name=n.name,
            ai_update_bq=bool(getattr(n, "ai_update_bq", True)),
            stored_quality=clamp_quality(n.baseball_quality),
            facts=facts_by_nation[n.id],
            partial=max(0.0, float(getattr(n, "bq_partial", 0.0) or 0.0)),
            previous_eligible=max(0, int(float(getattr(n, "bq_score", 0.0) or 0.0))),
            leaked_rungs=_leaked_rung_set(getattr(n, "bq_leaked_rungs", None)),
        )
        for n in nations
    }

    teams = list(db.scalars(select(Team)).all())
    national_ids: dict[int, int] = {}
    for team in teams:
        if is_national_team(team):
            nid = by_name.get((team.name or "").strip().lower())
            if nid is not None:
                national_ids[team.id] = nid

    clubs_by_nation: dict[int, list[Team]] = defaultdict(list)
    for team in teams:
        if not is_club_team(team):
            continue
        nid = _nation_id_for_club(team, by_name, by_abbr)
        if nid is None:
            continue
        clubs_by_nation[nid].append(team)
        if team.league_id is not None:
            snapshots[nid].league_ids.add(int(team.league_id))

    teams_by_id = {team.id: team for team in teams}
    leagues = list(db.scalars(select(League)).all())
    league_by_id = {league.id: league for league in leagues}
    clubs_in_league: dict[int, int] = defaultdict(int)
    for team in teams:
        if is_club_team(team) and team.league_id is not None:
            clubs_in_league[int(team.league_id)] += 1
    for league in leagues:
        region = (league.region or "").strip()
        if not region or (league.type or "").lower() != "club":
            continue
        nid = by_name.get(region.lower()) or by_abbr.get(region.upper())
        if nid is None:
            continue
        facts_by_nation[nid].has_domestic_league = True
        facts_by_nation[nid].founded.append((int(league.prestige or 1), int(clubs_in_league.get(league.id, 0))))

    for nid, facts in facts_by_nation.items():
        facts.club_count = len(clubs_by_nation.get(nid, []))
        for club in clubs_by_nation.get(nid, []):
            league = league_by_id.get(int(club.league_id)) if club.league_id is not None else None
            if league is not None:
                facts.club_league_prestiges.append(int(league.prestige or 1))

    ratings = {rating.nation_id: rating for rating in db.scalars(select(NationRating)).all()}
    tournaments = list(db.scalars(select(Tournament)).all())
    for tournament in tournaments:
        prestige = max(1, min(10, int(getattr(tournament, "prestige", 5) or 5)))
        field_size = tournament_field_size(db, tournament)
        age_band = (getattr(tournament, "age_band", None) or None)
        family = bool((getattr(tournament, "family_key", None) or "").strip())
        youth = (age_band or "").strip().lower() in {"u18", "u21"}
        champion = tournament_champion_team(db, tournament.id)
        # Deep places past top 4 from final-stage olympic ranking (8 / 16 / 32 …).
        places: dict[int, int] = dict(tournament_finishing_places(db, tournament.id))
        reached_map = _reached_exact_by_team(db, tournament)
        # Reaching last N on the winners tree also means finished top N.
        for team_id, sizes in reached_map.items():
            if not sizes:
                continue
            best_known = min(int(size) for size in sizes)
            current = places.get(team_id)
            places[team_id] = best_known if current is None else min(current, best_known)
        entry_ids = {
            int(entry.team_id)
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)
            ).all()
            if entry.team_id is not None
        }
        opponent_elo: float | None = None
        if champion is not None:
            opponent_id = _final_opponent_id(db, tournament, champion.id)
            opponent = teams_by_id.get(opponent_id) if opponent_id is not None else None
            if opponent is not None:
                opponent_nation = _nation_id_for_any_team(opponent, by_name, national_ids, by_abbr)
                rating = ratings.get(opponent_nation) if opponent_nation is not None else None
                if rating is not None and int(rating.games_played or 0) > 0:
                    opponent_elo = float(rating.rating or 0.0)

        buckets: dict[tuple[int, str], dict] = {}
        for team_id in set(places) | set(reached_map) | entry_ids:
            team = teams_by_id.get(team_id)
            if team is None:
                continue
            if is_national_team(team):
                source = "nt"
            elif is_club_team(team):
                source = "club"
            else:
                continue
            nid = _nation_id_for_any_team(team, by_name, national_ids, by_abbr)
            if nid is None:
                continue
            bucket = buckets.setdefault(nid, {}).setdefault(source, {"place": None, "reached": set(), "in_field": False})
            bucket["in_field"] = True
            if team_id in places:
                place = places[team_id]
                bucket["place"] = place if bucket["place"] is None else min(bucket["place"], place)
            if team_id in reached_map:
                bucket["reached"] |= reached_map[team_id]

        host_id = getattr(tournament, "host_nation_id", None)
        if host_id in facts_by_nation:
            facts_by_nation[int(host_id)].hosted.append(prestige)

        for nid, sources in buckets.items():
            for source, bucket in sources.items():
                facts = facts_by_nation[nid]
                facts.events.append(
                    EventRecord(
                        prestige=prestige,
                        field_size=field_size,
                        place=bucket["place"],
                        reached_exact=frozenset(bucket["reached"]),
                        in_field=True,
                        team_source=source,
                        age_band=age_band,
                        family=family,
                    )
                )
                if source == "nt" and prestige >= 10 and 8 in bucket["reached"]:
                    facts.world_cup_quarterfinal = True
                if youth:
                    continue
                if bucket["place"] is not None and bucket["place"] <= 4 and field_size >= MIN_LARGE_FIELD_TEAMS:
                    facts.top4_large_field = True
                if bucket["place"] == 1 and field_size >= MIN_LARGE_FIELD_TEAMS:
                    facts.win_large_field = True
                if bucket["place"] is not None and bucket["place"] <= 4 and prestige in (8, 9):
                    facts.top4_prestige_8_9 = True
                if bucket["place"] == 1 and prestige in (8, 9):
                    facts.win_prestige_8_9 = True
                if bucket["place"] is not None and bucket["place"] <= 4 and prestige == 10:
                    facts.prestige_10_top4_count += 1
                if bucket["place"] == 1 and prestige == 10:
                    facts.prestige_10_win_count += 1

    # SIM-474: "International wins ≥ N" means individual games won by a
    # national team, not tournament championships. Jack's lay-up milestone is
    # one international game win. Event titles remain event_result facts above.
    # Count only finalized, decisive games; ties do not produce a winner.
    seen_game_ids: set[int] = set()
    for tournament_game in db.scalars(select(TournamentGame)).all():
        if tournament_game.game_id in seen_game_ids:
            continue
        seen_game_ids.add(tournament_game.game_id)
        game = db.get(Game, tournament_game.game_id)
        if (
            game is None
            or game.status != "final"
            or game.home_score == game.away_score
        ):
            continue
        tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
        if tournament is None or not _is_international_result(tournament):
            continue
        winner_id = (
            game.home_team_id if game.home_score > game.away_score else game.away_team_id
        )
        loser_id = (
            game.away_team_id if game.home_score > game.away_score else game.home_team_id
        )
        winner_team = teams_by_id.get(winner_id)
        if winner_team is None or not is_national_team(winner_team):
            continue
        winner_nid = _nation_id_for_any_team(
            winner_team, by_name, national_ids, by_abbr
        )
        if winner_nid is None:
            continue
        loser_team = teams_by_id.get(loser_id)
        loser_nid = (
            _nation_id_for_any_team(loser_team, by_name, national_ids, by_abbr)
            if loser_team is not None
            else None
        )
        rating = ratings.get(loser_nid) if loser_nid is not None else None
        opponent_elo = (
            float(rating.rating or 0.0)
            if rating is not None and int(rating.games_played or 0) > 0
            else None
        )
        prestige = max(1, min(10, int(getattr(tournament, "prestige", 5) or 5)))
        facts = facts_by_nation[winner_nid]
        facts.intl_win_count += 1
        facts.intl_results.append((prestige, opponent_elo))

    # SIM-368 affiliation: active nationals on this nation's NT roster or a
    # domestic club of that nation. Diaspora on foreign clubs do not count.
    qualifying_player_ids: dict[int, list[int]] = defaultdict(list)
    for player in db.scalars(select(Player).where(Player.is_active.is_(True))).all():
        if player.nation_id is None or player.team_id is None:
            continue
        team = teams_by_id.get(player.team_id)
        if team is None:
            continue
        facts = facts_by_nation.get(player.nation_id)
        if facts is None:
            continue
        if is_club_team(team) and team.league_id is not None:
            league = league_by_id.get(int(team.league_id))
            if league is not None:
                facts.roster_prestiges.append(int(league.prestige or 1))
            club_nation = _nation_id_for_club(team, by_name, by_abbr)
            if club_nation == player.nation_id:
                qualifying_player_ids[player.nation_id].append(player.id)
        elif is_national_team(team) and national_ids.get(team.id) == player.nation_id:
            qualifying_player_ids[player.nation_id].append(player.id)

    all_qualifying = [pid for ids in qualifying_player_ids.values() for pid in ids]
    latest_overall: dict[int, tuple[int, int]] = {}
    if all_qualifying:
        for row in db.scalars(
            select(PlayerSkills).where(PlayerSkills.player_id.in_(all_qualifying))
        ).all():
            previous = latest_overall.get(row.player_id)
            season = int(row.season)
            if previous is None or season >= previous[0]:
                latest_overall[row.player_id] = (season, int(row.overall or 0))
    for nid, player_ids in qualifying_player_ids.items():
        best = 0
        for player_id in player_ids:
            entry = latest_overall.get(player_id)
            if entry is not None:
                best = max(best, entry[1])
        facts_by_nation[nid].max_player_overall = best

    histories = list(db.scalars(select(TeamSeasonHistory)).all())
    history_by_team_season = {(row.team_id, row.season): row for row in histories}
    season_clubs: dict[tuple[int, int], list[int]] = defaultdict(list)
    season_tables: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for row in histories:
        team = teams_by_id.get(row.team_id)
        if team is None or not is_club_team(team):
            continue
        nid = _nation_id_for_club(team, by_name, by_abbr)
        if nid is None:
            continue
        league = league_by_id.get(int(row.league_id)) if row.league_id is not None else None
        row_prestige = int(league.prestige or 1) if league is not None else 1
        season_clubs[(nid, int(row.season))].append(row_prestige)
        if row.final_standing is not None:
            season_tables[(nid, int(row.season))].append((int(row.final_standing), row_prestige))
        if (row.movement or "") != "promoted":
            continue
        nxt = history_by_team_season.get((row.team_id, int(row.season) + 1))
        dest_id = nxt.league_id if nxt is not None and nxt.league_id is not None else team.league_id
        dest = league_by_id.get(int(dest_id)) if dest_id is not None else None
        if dest is not None:
            facts_by_nation[nid].promotions.append(int(dest.prestige or 1))
    for (nid, season), prestiges in season_clubs.items():
        facts_by_nation[nid].seasons.append(
            SeasonFact(
                season=season,
                club_count=len(prestiges),
                club_prestiges=tuple(prestiges),
                table=tuple(season_tables.get((nid, season), ())),
            )
        )

    for rating in ratings.values():
        facts = facts_by_nation.get(rating.nation_id)
        if facts is None:
            continue
        facts.nt_elo = float(rating.rating or 0.0)
        facts.nt_elo_games = int(rating.games_played or 0)
        facts.nt_elo_level = elo_ladder_level(facts.nt_elo, facts.nt_elo_games)

    for snap in snapshots.values():
        snap.eligible_level = eligible_level_from_facts(snap.facts, rows=resolved_rows)

    return list(snapshots.values())


def _neighbor_is_rich_enough(snap: NationBqSnapshot, other: NationBqSnapshot, growth: BqGrowth) -> bool:
    if growth.leak_trigger == TRIGGER_NEW_RUNG_GAP2:
        return other.stored_quality >= snap.stored_quality + 2
    return other.stored_quality > snap.stored_quality


def _higher_neighbor_details(
    snap: NationBqSnapshot,
    snapshots: list[NationBqSnapshot],
    growth: BqGrowth,
) -> list[str]:
    """Neighbors who can leak into this nation under the current source and gap knobs."""
    details: list[str] = []
    by_name = {other.name.casefold(): other for other in snapshots}
    for border_name in sorted(land_neighbor_names(snap.name)):
        other = by_name.get(border_name.casefold())
        if other is None or other.nation_id == snap.nation_id:
            continue
        if _neighbor_is_rich_enough(snap, other, growth):
            details.append(f"land border with {other.name} (BQ {other.stored_quality})")
    if growth.neighbor_sources == NEIGHBOR_LAND_AND_LEAGUE:
        for other in snapshots:
            if other.nation_id == snap.nation_id:
                continue
            if not (snap.league_ids & other.league_ids):
                continue
            if not _neighbor_is_rich_enough(snap, other, growth):
                continue
            details.append(f"same club league as {other.name} (BQ {other.stored_quality})")
    return details


def _leak_request(
    snap: NationBqSnapshot,
    snapshots: list[NationBqSnapshot],
    growth: BqGrowth,
    eligible: int,
    current: int,
) -> tuple[float, list[str]]:
    """How much leak this rung qualifies for, before the yearly cap trims it."""
    if growth.neighbor_leak <= 0:
        return 0.0, []
    if growth.leak_once and eligible in snap.leaked_rungs:
        return 0.0, []
    if growth.leak_trigger == TRIGGER_NEW_RUNG_GAP2:
        if eligible <= snap.previous_eligible:
            return 0.0, []
    elif eligible <= current:
        return 0.0, []
    details = _higher_neighbor_details(snap, snapshots, growth)
    if not details:
        return 0.0, []
    return growth.neighbor_leak, details


_AGGREGATE_REASON_BY_KIND = {
    "clubs": "clubs",
    "intl_wins": "international_win",
    "found_league": "professional_league",
    "elo": "national_team_elo",
}


def _reason_keys_at_level(
    facts: NationLadderFacts,
    ladder: dict | list | None,
    level: int,
) -> set[str] | None:
    """Reason keys for ladder rows that actually supply ``level``.

    A nation can satisfy rung 1 (one international game win) and rung 6 (an
    event title) at the same time.  The movement report must attribute a 0→6
    jump to the rung-6 recipe, not repeat every lower accomplishment.  Custom
    event rows use their own id as the reason key; aggregate rows (clubs,
    international wins, league founding, Elo) keep their shared report key.
    """
    if ladder is None:
        return None
    keys: set[str] = set()
    for row in resolve_rows(ladder):
        if not row.enabled or row.builtin or row.rung != level:
            continue
        if not _row_met(facts, row):
            continue
        keys.add(_AGGREGATE_REASON_BY_KIND.get(row.kind, row.id))
    return keys


def _group_changes(changed: list[dict]) -> list[dict]:
    buckets: dict[str, list[dict]] = defaultdict(list)
    labels: dict[str, str] = {}
    for row in changed:
        for reason in row.get("reasons") or []:
            key = str(reason.get("key") or "")
            if not key:
                continue
            buckets[key].append(row)
            labels.setdefault(key, str(reason.get("detail") or key))
    groups: list[dict] = []
    # Built-in/aggregate reasons keep their deliberate order. Commissioner-added
    # rows are not in REASON_ORDER, so append them by their authored label rather
    # than silently dropping the group (SIM-474).
    ordered_keys = [key for key in REASON_ORDER if buckets.get(key)]
    custom_keys = sorted(
        (key for key in buckets if key not in REASON_ORDER),
        key=lambda key: (labels.get(key, key).lower(), key),
    )
    for key in [*ordered_keys, *custom_keys]:
        rows = buckets.get(key) or []
        if not rows:
            continue
        label = REASON_LABELS.get(key) or labels.get(key) or key
        groups.append({"reason": key, "label": label, "rows": rows})
    return groups


def run_bq_auto_adjust(
    db: Session,
    *,
    as_of_season: int,
    dry_run: bool = False,
    spread_mode: str | None = None,
) -> dict:
    """
    Assign stored baseball_quality from the milestone ladder for AI-managed nations.

    Total stored BQ (integer + partial + neighbor leak) rises by at most Max climb.
    Leak applies only when the growth knobs say so, and at most once per eligible
    rung when leak-once is on. Isolated islands do not get the neighbor bump.
    Sticky nations (ai_update_bq=False) are unchanged.

    dry_run previews the report and does not write. Confirm still applies the write.
    """
    growth = preset_growth(spread_mode) if spread_mode is not None else get_bq_growth(db)
    meta = db.get(WorldMeta, 1)
    stored_ladder = getattr(meta, "bq_ladder", None) if meta is not None else None
    ladder_for_reasons = stored_ladder if isinstance(stored_ladder, dict) else None
    snapshots = collect_nation_ladder(db)
    changed: list[dict] = []
    for snap in snapshots:
        nation = db.get(Nation, snap.nation_id)
        if nation is None:
            continue
        eligible = clamp_quality(snap.eligible_level)
        if not snap.ai_update_bq:
            snap.assigned_level = snap.stored_quality
            if not dry_run:
                nation.bq_score = float(eligible)
                nation.bq_last_adjusted_season = int(as_of_season)
            continue

        current = clamp_quality(nation.baseball_quality)
        partial = max(0.0, float(getattr(nation, "bq_partial", snap.partial) or 0.0))
        contagion, neighbor_details = _leak_request(snap, snapshots, growth, eligible, current)
        new_level, new_partial, _milestone_gain, applied = project_stored_bq(
            current,
            partial,
            eligible,
            contagion,
            max_climb=growth.max_climb,
        )
        snap.assigned_level = new_level
        stored_before = float(current) + partial
        stored_after = float(new_level) + new_partial
        if abs(stored_after - stored_before) > 1e-9:
            reasons = (
                milestone_reasons(snap.facts, ladder_for_reasons)
                if eligible > current or eligible > snap.previous_eligible
                else []
            )
            # SIM-474: when a nation qualifies at multiple rungs (e.g. one
            # international game win at rung 2 and an event title at rung 6),
            # only the rung that actually set eligibility explains this move.
            # Otherwise a rung-2 reason appears next to BQ 0 → 6.
            reason_keys = _reason_keys_at_level(
                snap.facts, ladder_for_reasons, eligible
            )
            if reason_keys is not None:
                # Keep supporting facts that are useful context, but never
                # attribute the move to a lower-rung achievement. In
                # particular, "1 international win" must not explain a 0→6
                # jump whose real trigger is an event-title row.
                supporting: set[str] = set()
                if "professional_league" in reason_keys:
                    # The founding recipe is corroborated by the club count.
                    supporting.add("clubs")
                reasons = [
                    reason
                    for reason in reasons
                    if reason.get("key") in reason_keys
                    or reason.get("key") in supporting
                ]
            if applied > 0:
                reasons.append(
                    {
                        "key": "neighbor",
                        "detail": "; ".join(neighbor_details),
                    }
                )
            changed.append(
                {
                    "nation_id": nation.id,
                    "name": nation.name,
                    "from": int(current),
                    "to": int(new_level),
                    "from_stored": stored_before,
                    "to_stored": stored_after,
                    "from_label": format_stored_bq(current, partial),
                    "to_label": format_stored_bq(new_level, new_partial),
                    "eligible": eligible,
                    "club_count": snap.facts.club_count,
                    "partial_from": partial,
                    "partial_to": new_partial,
                    "contagion": applied,
                    "reasons": reasons,
                }
            )
        if dry_run:
            continue
        nation.bq_score = float(eligible)
        nation.bq_last_adjusted_season = int(as_of_season)
        nation.baseball_quality = new_level
        nation.bq_partial = new_partial
        if applied > 1e-9:
            nation.bq_leaked_rungs = sorted(snap.leaked_rungs | {eligible})

    if not dry_run:
        db.flush()
    return {
        "season": as_of_season,
        "nations_scored": len(snapshots),
        "changed": changed,
        "bq_groups": _group_changes(changed),
        "max_delta": growth.max_climb,
        "dry_run": dry_run,
        "spread_mode": growth.preset,
        "spread_label": growth.label,
        "contagion_step": growth.neighbor_leak,
        "bq_growth": growth_to_dict(growth),
    }


__all__ = [
    "MAX_LEVEL_DELTA_PER_SEASON",
    "MIN_LARGE_FIELD_TEAMS",
    "SPREAD_HISTORIC",
    "SPREAD_MODERN",
    "REASON_LABELS",
    "NationLadderFacts",
    "NationBqSnapshot",
    "eligible_level_from_facts",
    "elo_ladder_level",
    "apply_level_delta",
    "project_stored_bq",
    "format_stored_bq",
    "get_bq_spread_mode",
    "set_bq_spread_mode",
    "get_bq_growth",
    "set_bq_growth_preset",
    "update_bq_growth",
    "get_bq_ladder",
    "update_bq_ladder",
    "use_builtins_enabled",
    "empty_world_ladder",
    "growth_to_dict",
    "ladder_field_rows",
    "ladder_kind_catalog",
    "resolve_rows",
    "preset_growth",
    "PRESET_HISTORIC_SLOW",
    "PRESET_HISTORIC_RAPID",
    "PRESET_MODERN",
    "tournament_field_size",
    "collect_nation_ladder",
    "run_bq_auto_adjust",
    "QUALITY_MIN",
    "QUALITY_MAX",
]
