"""
FILE GUIDE — Baseball-quality ladder recipes (SIM-321)
======================================================
Parameterized milestones. One event-result recipe covers place, last-X,
field size, a club reach, family events, and youth. Other facts (clubs,
leagues, Elo, hosting, talent, promotion, consecutive seasons) are their
own kinds. World Cup quarterfinal is not a kind: the default row is last 8
at prestige >= 10, once, on the final-stage winners tree.
"""

from __future__ import annotations

from dataclasses import dataclass, field

YOUTH_BANDS = frozenset({"u18", "u21"})
AGE_BANDS = frozenset({"open", "senior", "youth"})
TEAM_SOURCES = frozenset({"any", "nt", "club"})
EVENT_RESULTS = frozenset({"place", "last", "reach"})
CONSECUTIVE_INNERS = frozenset({"clubs", "clubs_in_league", "league_table"})

# Old extra-row kinds, rewritten as recipes when a save is loaded.
_LEGACY_EXTRA_KINDS = frozenset(
    {
        "clubs",
        "elo",
        "large_field_top4",
        "large_field_win",
        "prestige_8_9_top4",
        "prestige_8_9_win",
        "prestige_10_top4",
        "prestige_10_win",
        "world_cup_quarterfinal",
    }
)


@dataclass(frozen=True)
class EventRecord:
    """One nation's result in one event, for one team source (national or club)."""

    prestige: int
    field_size: int
    place: int | None = None
    reached_exact: frozenset[int] = field(default_factory=frozenset)
    in_field: bool = False
    team_source: str = "any"
    age_band: str | None = None
    family: bool = False


@dataclass(frozen=True)
class SeasonFact:
    """One season of club infrastructure and league-table finishes."""

    season: int
    club_count: int = 0
    club_prestiges: tuple[int, ...] = ()
    table: tuple[tuple[int, int], ...] = ()


def _age_options() -> list[dict[str, str]]:
    return [
        {"value": "senior", "label": "Senior"},
        {"value": "youth", "label": "U18 / U21"},
        {"value": "open", "label": "Open"},
    ]


def _source_options() -> list[dict[str, str]]:
    return [
        {"value": "any", "label": "National team or club"},
        {"value": "nt", "label": "National team"},
        {"value": "club", "label": "Club"},
    ]


def _num(
    key: str,
    label: str,
    default: int | None,
    minimum: int,
    maximum: int,
    *,
    optional: bool = False,
) -> dict:
    return {
        "key": key,
        "label": label,
        "type": "number",
        "default": default,
        "min": minimum,
        "max": maximum,
        "optional": optional,
    }


def _select(key: str, label: str, default: str, options: list[dict[str, str]]) -> dict:
    return {"key": key, "label": label, "type": "select", "default": default, "options": options}


def _event_knobs(*, place: int, prestige: int | None, times: int, age: str, source: str, field: int | None = None) -> list[dict]:
    knobs = [_num("place", "Place (top X)" if place != 1 else "Place", place, 1, 64)]
    if field is not None:
        knobs.append(_num("field_min", "Field ≥", field, 2, 512))
    knobs.append(
        _num(
            "prestige_min",
            "Prestige ≥",
            None if prestige is None else prestige,
            1,
            10,
            optional=prestige is None,
        )
    )
    knobs.append(_num("times", "Times", times, 1, 100))
    knobs.append(_select("age_band", "Age band", age, _age_options()))
    knobs.append(_select("team_source", "Team", source, _source_options()))
    return knobs


def _preset(
    preset_id: str,
    kind: str,
    label: str,
    params: dict,
    knobs: list[dict],
) -> dict:
    return {"id": preset_id, "kind": kind, "label": label, "params": params, "knobs": knobs}


# Add-milestone catalog. Event presets share the event_result engine.
RECIPE_PRESETS: tuple[dict, ...] = (
    _preset(
        "compound",
        "compound",
        "Compound: any or N of M custom conditions",
        {"conditions": [], "operator": "any", "required": 1},
        [],
    ),
    _preset(
        "top_at_prestige",
        "event_result",
        "Top X at prestige ≥ Y",
        {"result": "place", "place": 4, "prestige_min": 8, "times": 1, "age_band": "senior", "team_source": "any", "family": False},
        _event_knobs(place=4, prestige=8, times=1, age="senior", source="any"),
    ),
    _preset(
        "win_prestige",
        "event_result",
        "Win at prestige ≥ Y",
        {"result": "place", "place": 1, "prestige_min": 8, "times": 1, "age_band": "senior", "team_source": "any", "family": False},
        _event_knobs(place=1, prestige=8, times=1, age="senior", source="any"),
    ),
    _preset(
        "reach_last",
        "event_result",
        "Reach last X at prestige ≥ Y",
        {
            "result": "last",
            "place": 8,
            "prestige_min": 10,
            "times": 1,
            "age_band": "open",
            "team_source": "nt",
            "family": False,
        },
        _event_knobs(place=8, prestige=10, times=1, age="open", source="nt"),
    ),
    _preset(
        "field_place",
        "event_result",
        "Top X in a field of ≥ N",
        {
            "result": "place",
            "place": 4,
            "field_min": 8,
            "prestige_min": None,
            "times": 1,
            "age_band": "senior",
            "team_source": "any",
            "family": False,
        },
        _event_knobs(place=4, prestige=None, times=1, age="senior", source="any", field=8),
    ),
    _preset(
        "clubs",
        "clubs",
        "N clubs",
        {"count": 4},
        [_num("count", "Number of clubs", 4, 1, 500)],
    ),
    _preset(
        "clubs_in_league",
        "clubs_in_league",
        "N clubs in a league of prestige ≥ Y",
        {"count": 8, "prestige_min": 8},
        [_num("count", "Number of clubs", 8, 1, 500), _num("prestige_min", "Prestige ≥", 8, 1, 10)],
    ),
    _preset(
        "found_league",
        "found_league",
        "Found a professional league",
        {"min_clubs": 4, "prestige_min": 5},
        [_num("min_clubs", "Minimum clubs", 4, 1, 500), _num("prestige_min", "Prestige ≥", 5, 1, 10)],
    ),
    _preset(
        "league_table",
        "league_table",
        "League table top X, prestige ≥ Y",
        {"place": 4, "prestige_min": 8, "times": 1},
        [
            _num("place", "Place (top X)", 4, 1, 30),
            _num("prestige_min", "Prestige ≥", 8, 1, 10),
            _num("times", "Times", 1, 1, 100),
        ],
    ),
    _preset(
        "club_reach",
        "event_result",
        "Club reaches a prestige ≥ Y event",
        {
            "result": "reach",
            "prestige_min": 8,
            "times": 1,
            "age_band": "senior",
            "team_source": "club",
            "family": False,
        },
        [
            _num("prestige_min", "Prestige ≥", 8, 1, 10),
            _num("times", "Times", 1, 1, 100),
            _select("age_band", "Age band", "senior", _age_options()),
        ],
    ),
    _preset(
        "elo",
        "elo",
        "National-team Elo ≥ X",
        {"rating": 1750},
        [_num("rating", "Elo rating", 1750, 1, 4000)],
    ),
    _preset(
        "host",
        "host",
        "Host a prestige ≥ Y event",
        {"prestige_min": 8, "times": 1},
        [_num("prestige_min", "Prestige ≥", 8, 1, 10), _num("times", "Times", 1, 1, 100)],
    ),
    _preset(
        "intl_wins",
        "intl_wins",
        "International wins ≥ N",
        {"wins": 3, "opponent_elo_min": None, "prestige_min": None},
        [
            _num("wins", "Wins", 3, 1, 100),
            _num("opponent_elo_min", "Opponent Elo ≥", 1, 1, 4000, optional=True),
            _num("prestige_min", "Prestige ≥", 1, 1, 10, optional=True),
        ],
    ),
    _preset(
        "players_on_rosters",
        "players_on_rosters",
        "N players on prestige ≥ Y club rosters",
        {"count": 5, "prestige_min": 8},
        [_num("count", "Players", 5, 1, 500), _num("prestige_min", "Prestige ≥", 8, 1, 10)],
    ),
    _preset(
        "player_overall",
        "player_overall",
        "Have a player with overall > X",
        {"overall": 70},
        [_num("overall", "Overall >", 70, 1, 99)],
    ),
    _preset(
        "promotion",
        "promotion",
        "Club promoted into a league of prestige ≥ Y",
        {"prestige_min": 8},
        [_num("prestige_min", "Prestige ≥", 8, 1, 10)],
    ),
    _preset(
        "family_place",
        "event_result",
        "Top X in a family event of prestige ≥ Y",
        {
            "result": "place",
            "place": 1,
            "prestige_min": 8,
            "times": 1,
            "age_band": "senior",
            "team_source": "any",
            "family": True,
        },
        _event_knobs(place=1, prestige=8, times=1, age="senior", source="any"),
    ),
    _preset(
        "youth_place",
        "event_result",
        "Youth top X at prestige ≥ Y",
        {
            "result": "place",
            "place": 4,
            "prestige_min": 8,
            "times": 1,
            "age_band": "youth",
            "team_source": "any",
            "family": False,
        },
        [
            _num("place", "Place (top X)", 4, 1, 64),
            _num("prestige_min", "Prestige ≥", 8, 1, 10),
            _num("times", "Times", 1, 1, 100),
            _select("team_source", "Team", "any", _source_options()),
        ],
    ),
    _preset(
        "consecutive",
        "consecutive",
        "Consecutive seasons",
        {"inner": "clubs", "years": 3, "count": 8, "prestige_min": 8, "place": 4},
        [
            _select(
                "inner",
                "Hold",
                "clubs",
                [
                    {"value": "clubs", "label": "N clubs"},
                    {"value": "clubs_in_league", "label": "N clubs in a prestige league"},
                    {"value": "league_table", "label": "League table top X"},
                ],
            ),
            _num("years", "Consecutive years", 3, 1, 100),
            _num("count", "Clubs (for club recipes)", 8, 1, 500),
            _num("place", "Place (for the table)", 4, 1, 30),
            _num("prestige_min", "Prestige ≥", 8, 1, 10),
        ],
    ),
)

_PRESETS_BY_ID = {item["id"]: item for item in RECIPE_PRESETS}

# SIM-488: the built-in / premade milestone pack is gone. These names remain
# as empty compatibility containers so older imports do not explode; only
# commissioner-authored rows form a ladder now.
BUILTIN_SPECS: tuple[dict, ...] = ()
BUILTIN_BY_ID: dict[str, dict] = {}
BUILTIN_IDS = frozenset(BUILTIN_BY_ID)

# Private migration data only. Old commissioner `_extra` rows used the premade
# recipe shapes; keep enough to interpret those saved rows without shipping a
# premade pack. None of these are offered or evaluated as ladder rows.
_LEGACY_EXTRA_EVENT_PARAMS: dict[str, dict] = {
    "large_field_top4": {
        "result": "place", "place": 4, "times": 1, "age_band": "senior",
        "team_source": "nt", "family": False, "field_min": 8,
    },
    "large_field_win": {
        "result": "place", "place": 1, "times": 1, "age_band": "senior",
        "team_source": "nt", "family": False, "field_min": 8,
    },
    "prestige_8_9_top4": {
        "result": "place", "place": 4, "times": 1, "age_band": "senior",
        "team_source": "nt", "family": False, "prestige_min": 8, "prestige_max": 9,
    },
    "prestige_8_9_win": {
        "result": "place", "place": 1, "times": 1, "age_band": "senior",
        "team_source": "nt", "family": False, "prestige_min": 8, "prestige_max": 9,
    },
    "prestige_10_top4": {
        "result": "place", "place": 4, "times": 3, "age_band": "senior",
        "team_source": "nt", "family": False, "prestige_min": 10,
    },
    "prestige_10_win": {
        "result": "place", "place": 1, "times": 2, "age_band": "senior",
        "team_source": "nt", "family": False, "prestige_min": 10,
    },
    "world_cup_quarterfinal": {
        "result": "last", "place": 8, "times": 1, "age_band": "open",
        "team_source": "nt", "family": False, "prestige_min": 10,
    },
}

# Pre-SIM-376 bare ids → NT + club twins. Saved rung / disabled maps land on both.
LEGACY_EVENT_SPLITS: dict[str, tuple[str, str]] = {
    "large_field_top4": ("large_field_top4_nt", "large_field_top4_club"),
    "large_field_win": ("large_field_win_nt", "large_field_win_club"),
    "prestige_8_9_top4": ("prestige_8_9_top4_nt", "prestige_8_9_top4_club"),
    "prestige_8_9_win": ("prestige_8_9_win_nt", "prestige_8_9_win_club"),
    "prestige_10_top4": ("prestige_10_top4_nt", "prestige_10_top4_club"),
    "prestige_10_win": ("prestige_10_win_nt", "prestige_10_win_club"),
}


def ladder_kind_catalog() -> list[dict[str, object]]:
    """Presets the add-milestone control can offer. Neighbor leak is not here."""
    catalog: list[dict[str, object]] = []
    for preset in RECIPE_PRESETS:
        catalog.append(
            {
                "id": preset["id"],
                "kind": preset["kind"],
                "label": preset["label"],
                "knobs": preset["knobs"],
            }
        )
    return catalog


def _times_word(times: int) -> str:
    noun = "time" if times == 1 else "times"
    return f" ({times} {noun})" if times != 1 else ""


def _prestige_phrase(params: dict) -> str:
    low = params.get("prestige_min")
    high = params.get("prestige_max")
    if low is None and high is None:
        return ""
    if low is not None and high is not None:
        return f" at prestige {low}–{high}"
    if low is not None:
        return f" at prestige ≥ {low}"
    return f" at prestige ≤ {high}"


def recipe_label(kind: str, params: dict) -> str:
    """Plain-language label from knobs. Never names a specific cup."""
    if kind == "compound":
        conditions = params.get("conditions") if isinstance(params.get("conditions"), list) else []
        count = len(conditions)
        operator = str(params.get("operator") or "any").lower()
        if operator == "any":
            return f"Any of {count} custom conditions"
        required = max(1, min(count, int(params.get("required") or 1)))
        return f"{required} of {count} custom conditions"
    if kind == "clubs":
        count = int(params.get("count") or 1)
        noun = "club" if count == 1 else "clubs"
        return f"{count} {noun}"
    if kind == "clubs_in_league":
        count = int(params.get("count") or 1)
        noun = "club" if count == 1 else "clubs"
        return f"{count} {noun} in a league of prestige ≥ {int(params.get('prestige_min') or 1)}"
    if kind == "found_league":
        return (
            f"Found a professional league "
            f"({int(params.get('min_clubs') or 1)} clubs, prestige ≥ {int(params.get('prestige_min') or 1)})"
        )
    if kind == "league_table":
        times = int(params.get("times") or 1)
        return (
            f"League table top {int(params.get('place') or 1)}"
            f" at prestige ≥ {int(params.get('prestige_min') or 1)}{_times_word(times)}"
        )
    if kind == "elo":
        return f"National-team Elo {int(params.get('rating') or 0)}"
    if kind == "host":
        times = int(params.get("times") or 1)
        return f"Host a prestige ≥ {int(params.get('prestige_min') or 1)} event{_times_word(times)}"
    if kind == "intl_wins":
        wins = int(params.get("wins") or 1)
        noun = "win" if wins == 1 else "wins"
        text = f"{wins} international {noun}"
        if params.get("opponent_elo_min") is not None:
            text += f" vs Elo ≥ {int(params['opponent_elo_min'])}"
        if params.get("prestige_min") is not None:
            text += f" at prestige ≥ {int(params['prestige_min'])}"
        return text
    if kind == "players_on_rosters":
        count = int(params.get("count") or 1)
        noun = "player" if count == 1 else "players"
        return f"{count} {noun} on prestige ≥ {int(params.get('prestige_min') or 1)} club rosters"
    if kind == "player_overall":
        return f"Have a player with overall > {int(params.get('overall') or 0)}"
    if kind == "promotion":
        return f"Club promoted into a league of prestige ≥ {int(params.get('prestige_min') or 1)}"
    if kind == "consecutive":
        years = int(params.get("years") or 1)
        inner = str(params.get("inner") or "clubs")
        if inner == "clubs_in_league":
            core = recipe_label("clubs_in_league", params)
        elif inner == "league_table":
            core = (
                f"League table top {int(params.get('place') or 1)}"
                f" at prestige ≥ {int(params.get('prestige_min') or 1)}"
            )
        else:
            core = recipe_label("clubs", params)
        noun = "season" if years == 1 else "seasons"
        return f"{core} for {years} consecutive {noun}"
    if kind == "event_result":
        result = str(params.get("result") or "place")
        times = int(params.get("times") or 1)
        source = str(params.get("team_source") or "any")
        if result == "last":
            text = f"Reach last {int(params.get('place') or 8)}{_prestige_phrase(params)}"
        elif result == "reach":
            who = "Club reaches" if source == "club" else "Reach"
            text = f"{who} a{_prestige_phrase(params)} event".replace(" a at", " a")
            if not params.get("prestige_min") and not params.get("prestige_max"):
                text = "Club reaches an event" if source == "club" else "Reach an event"
        else:
            place = int(params.get("place") or 1)
            head = "Win" if place == 1 else f"Top {place}"
            text = head
            if params.get("field_min"):
                text += f" in a field of {int(params['field_min'])}+"
            text += _prestige_phrase(params)
        if params.get("family"):
            text += " in a family event"
        if params.get("age_band") == "youth":
            text = f"Youth {text[0].lower()}{text[1:]}" if text else "Youth finish"
        if source == "nt":
            text = f"NT: {text}"
        elif source == "club" and result != "reach":
            text = f"Club: {text}"
        return text + _times_word(times)
    return kind.replace("_", " ")


def _parse_int(value: object, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
        value = int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
        if not text.lstrip("-").isdigit():
            raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
        value = int(text)
    if not isinstance(value, int) or value < minimum or value > maximum:
        raise ValueError(f"{label} must be a whole number from {minimum} to {maximum}.")
    return value


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_optional_int(value: object, label: str, minimum: int, maximum: int) -> int | None:
    if _blank(value):
        return None
    return _parse_int(value, label, minimum, maximum)


def _apply_knob(params: dict, knob: dict, raw: dict) -> None:
    key = str(knob["key"])
    if key not in raw:
        return
    value = raw.get(key)
    kind = knob.get("type")
    if kind == "select":
        if _blank(value):
            return
        allowed = {str(option["value"]) for option in knob.get("options") or []}
        text = str(value).strip().lower()
        if text not in allowed:
            raise ValueError(f"{knob['label']} must be one of: {', '.join(sorted(allowed))}.")
        params[key] = text
        return
    if knob.get("optional") and _blank(value):
        params[key] = None
        return
    params[key] = _parse_int(value, str(knob["label"]), int(knob["min"]), int(knob["max"]))


def _threshold_alias(preset: dict, raw: dict) -> dict:
    """Older add calls send `threshold` for clubs and Elo."""
    if "threshold" not in raw:
        return raw
    merged = dict(raw)
    kind = preset["kind"]
    target = {
        "clubs": "count",
        "elo": "rating",
        "clubs_in_league": "count",
        "players_on_rosters": "count",
        "player_overall": "overall",
    }.get(kind)
    if target and target not in merged:
        merged[target] = raw.get("threshold")
    if kind == "intl_wins" and "wins" not in merged:
        merged["wins"] = raw.get("threshold")
    if kind == "event_result" and "times" not in merged and preset["params"].get("result") == "place":
        if int(preset["params"].get("times") or 1) != 1 or "times" in (knob["key"] for knob in preset["knobs"]):
            merged.setdefault("times", raw.get("threshold"))
    return merged


def params_for_add(raw: dict) -> tuple[str, dict, str]:
    """
    Return engine kind, params, and a label for a commissioner add.

    `kind` may be a catalog preset id (`top_at_prestige`) or, for clubs and
    Elo, the same id the older ladder already used.
    """
    if not isinstance(raw, dict):
        raise ValueError("A new milestone needs a kind and a rung.")
    preset_id = str(raw.get("kind") or raw.get("preset") or "").strip()
    preset = _PRESETS_BY_ID.get(preset_id)
    if preset is None:
        raise ValueError("Pick a milestone from the list.")
    params = dict(preset["params"])
    if preset_id == "compound":
        conditions = raw.get("conditions")
        if not isinstance(conditions, list) or len(conditions) < 2:
            raise ValueError("A compound milestone needs at least 2 custom conditions.")
        normalized: list[dict] = []
        for condition in conditions:
            if not isinstance(condition, dict):
                continue
            kind = str(condition.get("kind") or "").strip()
            condition_params = condition.get("params") if isinstance(condition.get("params"), dict) else {}
            if kind and kind != "compound":
                normalized.append({"kind": kind, "params": dict(condition_params)})
        if len(normalized) < 2:
            raise ValueError("A compound milestone needs at least 2 custom conditions.")
        operator = str(raw.get("operator") or "any").lower()
        if operator not in {"any", "n_of"}:
            raise ValueError("Compound operator must be any or n_of.")
        required = 1 if operator == "any" else int(raw.get("required") or 1)
        if operator == "n_of":
            required = max(1, min(len(normalized), required))
        params = {
            "conditions": normalized,
            "operator": "any" if operator == "any" else "n_of",
            "required": required,
        }
        return "compound", params, recipe_label("compound", params)
    incoming = _threshold_alias(preset, raw)
    for knob in preset["knobs"]:
        _apply_knob(params, knob, incoming)
    if preset_id == "family_place":
        params["family"] = True
    if preset_id == "youth_place":
        params["age_band"] = "youth"
    if preset_id == "reach_last":
        params["result"] = "last"
    if preset_id == "club_reach":
        params["result"] = "reach"
        params["team_source"] = "club"
    if preset_id == "win_prestige":
        params["result"] = "place"
    return preset["kind"], params, recipe_label(preset["kind"], params)


def params_key(kind: str, params: dict) -> tuple:
    """Identity of a recipe, ignoring rung (kind + sorted params)."""
    items = []
    for key in sorted(params):
        value = params[key]
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, str)):
            items.append((key, value))
    return (kind, tuple(items))


def _legacy_any_event_params(base_id: str, *, times: int | None = None) -> dict:
    """Old extra rows mixed club/NT; keep team_source=any so custom extras stay broad.

    SIM-488 removed the premade catalog, so read from private migration data
    rather than the now-empty ``BUILTIN_BY_ID``.
    """
    source = base_id.removesuffix("_nt")
    params = dict(_LEGACY_EXTRA_EVENT_PARAMS[source])
    params["team_source"] = "any"
    if times is not None:
        params["times"] = times
    return params


def legacy_extra_params(kind: str, threshold: int) -> tuple[str, dict] | None:
    """Rewrite a SIM-305 extra row into a recipe. Unknown kinds are dropped."""
    if kind == "clubs":
        return "clubs", {"count": threshold}
    if kind == "elo":
        return "elo", {"rating": threshold}
    if kind == "large_field_top4":
        return "event_result", _legacy_any_event_params("large_field_top4_nt")
    if kind == "large_field_win":
        return "event_result", _legacy_any_event_params("large_field_win_nt")
    if kind == "prestige_8_9_top4":
        return "event_result", _legacy_any_event_params("prestige_8_9_top4_nt")
    if kind == "prestige_8_9_win":
        return "event_result", _legacy_any_event_params("prestige_8_9_win_nt")
    if kind == "prestige_10_top4":
        return "event_result", _legacy_any_event_params("prestige_10_top4_nt", times=threshold)
    if kind == "prestige_10_win":
        return "event_result", _legacy_any_event_params("prestige_10_win_nt", times=threshold)
    if kind == "world_cup_quarterfinal":
        # SIM-488 removed the premade pack. Preserve the old last-eight recipe
        # as a self-contained custom row instead of indexing an empty catalog.
        params = dict(_LEGACY_EXTRA_EVENT_PARAMS["world_cup_quarterfinal"])
        params["team_source"] = "any"
        return "event_result", params
    if kind in _LEGACY_EXTRA_KINDS:
        return None
    return None


def _is_youth(age_band: str | None) -> bool:
    return (age_band or "").strip().lower() in YOUTH_BANDS


def _age_ok(event_age: str | None, recipe_age: str) -> bool:
    youth = _is_youth(event_age)
    if recipe_age == "youth":
        return youth
    if recipe_age == "senior":
        return not youth
    return True


def _source_ok(event_source: str, recipe_source: str) -> bool:
    if recipe_source in {"", "any"}:
        return True
    return (event_source or "") == recipe_source


def _event_ok(event: EventRecord, params: dict) -> bool:
    if not _age_ok(event.age_band, str(params.get("age_band") or "senior")):
        return False
    if not _source_ok(event.team_source, str(params.get("team_source") or "any")):
        return False
    if params.get("family") and not event.family:
        return False
    low = params.get("prestige_min")
    high = params.get("prestige_max")
    if low is not None and int(event.prestige) < int(low):
        return False
    if high is not None and int(event.prestige) > int(high):
        return False
    if params.get("field_min") is not None and int(event.field_size) < int(params["field_min"]):
        return False
    result = str(params.get("result") or "place")
    if result == "place":
        return event.place is not None and int(event.place) <= int(params.get("place") or 1)
    if result == "last":
        return int(params.get("place") or 0) in set(event.reached_exact)
    if result == "reach":
        return bool(event.in_field)
    return False


def _synthetic_events(facts: object) -> list[EventRecord]:
    """Unit-test facts predate event records. Turn the old booleans into events."""
    events: list[EventRecord] = []
    if getattr(facts, "win_large_field", False) or getattr(facts, "top4_large_field", False):
        place = 1 if getattr(facts, "win_large_field", False) else 4
        events.append(EventRecord(prestige=5, field_size=8, place=place, in_field=True, team_source="nt"))
    if getattr(facts, "win_prestige_8_9", False) or getattr(facts, "top4_prestige_8_9", False):
        place = 1 if getattr(facts, "win_prestige_8_9", False) else 4
        events.append(EventRecord(prestige=9, field_size=4, place=place, in_field=True, team_source="nt"))
    for _ in range(int(getattr(facts, "prestige_10_top4_count", 0) or 0)):
        events.append(EventRecord(prestige=10, field_size=2, place=4, in_field=True, team_source="nt"))
    for _ in range(int(getattr(facts, "prestige_10_win_count", 0) or 0)):
        events.append(EventRecord(prestige=10, field_size=2, place=1, in_field=True, team_source="nt"))
    if getattr(facts, "world_cup_quarterfinal", False):
        events.append(
            EventRecord(
                prestige=10,
                field_size=16,
                place=None,
                reached_exact=frozenset({8}),
                in_field=True,
                team_source="nt",
                age_band=None,
            )
        )
    return events


def _events_for(facts: object) -> list[EventRecord]:
    stored = list(getattr(facts, "events", None) or [])
    if stored:
        return stored
    return _synthetic_events(facts)


def _season_inner(snap: SeasonFact, params: dict) -> bool:
    inner = str(params.get("inner") or "")
    if inner == "clubs":
        return int(snap.club_count) >= int(params.get("count") or 1)
    if inner == "clubs_in_league":
        low = int(params.get("prestige_min") or 1)
        count = sum(1 for prestige in snap.club_prestiges if int(prestige) >= low)
        return count >= int(params.get("count") or 1)
    if inner == "league_table":
        low = int(params.get("prestige_min") or 1)
        place_max = int(params.get("place") or 1)
        return any(int(place) <= place_max and int(prestige) >= low for place, prestige in snap.table)
    return False


def _consecutive_met(facts: object, params: dict) -> bool:
    inner = str(params.get("inner") or "")
    if inner not in CONSECUTIVE_INNERS:
        return False
    years = int(params.get("years") or 1)
    snaps = sorted(getattr(facts, "seasons", None) or [], key=lambda item: int(item.season))
    streak = 0
    previous: int | None = None
    for snap in snaps:
        if _season_inner(snap, params):
            if previous is not None and int(snap.season) == previous + 1:
                streak += 1
            else:
                streak = 1
            previous = int(snap.season)
        else:
            streak = 0
            previous = None
        if streak >= years:
            return True
    return False


def recipe_met(facts: object, kind: str, params: dict, *, elo_band: int = 0) -> bool:
    """True when this nation's history satisfies the recipe."""
    if kind == "compound":
        conditions = params.get("conditions") if isinstance(params.get("conditions"), list) else []
        met_count = sum(
            1
            for condition in conditions
            if isinstance(condition, dict)
            and recipe_met(facts, str(condition.get("kind") or ""), condition.get("params") or {}, elo_band=elo_band)
        )
        operator = str(params.get("operator") or "any").lower()
        if operator == "any":
            return met_count >= 1
        required = max(1, int(params.get("required") or 1))
        return met_count >= required
    if kind == "clubs":
        return int(getattr(facts, "club_count", 0) or 0) >= int(params.get("count") or 1)
    if kind == "clubs_in_league":
        low = int(params.get("prestige_min") or 1)
        prestiges = list(getattr(facts, "club_league_prestiges", None) or [])
        return sum(1 for prestige in prestiges if int(prestige) >= low) >= int(params.get("count") or 1)
    if kind == "found_league":
        need = int(params.get("min_clubs") or 1)
        low = int(params.get("prestige_min") or 1)
        founded = list(getattr(facts, "founded", None) or [])
        if founded:
            return any(int(prestige) >= low and int(clubs) >= need for prestige, clubs in founded)
        return bool(getattr(facts, "has_domestic_league", False)) and need <= 1 and low <= 1
    if kind == "league_table":
        hits = 0
        low = int(params.get("prestige_min") or 1)
        place_max = int(params.get("place") or 1)
        for snap in getattr(facts, "seasons", None) or []:
            if any(int(place) <= place_max and int(prestige) >= low for place, prestige in snap.table):
                hits += 1
        return hits >= int(params.get("times") or 1)
    if kind == "elo":
        if elo_band and int(getattr(facts, "nt_elo_level", 0) or 0) >= elo_band:
            return True
        return int(getattr(facts, "nt_elo_games", 0) or 0) > 0 and float(getattr(facts, "nt_elo", 0) or 0) >= float(
            params.get("rating") or 0
        )
    if kind == "host":
        low = int(params.get("prestige_min") or 1)
        hosted = list(getattr(facts, "hosted", None) or [])
        return sum(1 for prestige in hosted if int(prestige) >= low) >= int(params.get("times") or 1)
    if kind == "intl_wins":
        need = int(params.get("wins") or 1)
        low = params.get("prestige_min")
        elo_min = params.get("opponent_elo_min")
        results = list(getattr(facts, "intl_results", None) or [])
        if results:
            matched = 0
            for prestige, opponent in results:
                if low is not None and int(prestige or 0) < int(low):
                    continue
                if elo_min is not None and (opponent is None or float(opponent) < float(elo_min)):
                    continue
                matched += 1
            return matched >= need
        if low is None and elo_min is None:
            return int(getattr(facts, "intl_win_count", 0) or 0) >= need
        return False
    if kind == "players_on_rosters":
        low = int(params.get("prestige_min") or 1)
        prestiges = list(getattr(facts, "roster_prestiges", None) or [])
        return sum(1 for prestige in prestiges if int(prestige) >= low) >= int(params.get("count") or 1)
    if kind == "player_overall":
        # Strictly greater than X — "overall over X".
        return int(getattr(facts, "max_player_overall", 0) or 0) > int(params.get("overall") or 0)
    if kind == "promotion":
        low = int(params.get("prestige_min") or 1)
        return any(int(prestige) >= low for prestige in (getattr(facts, "promotions", None) or []))
    if kind == "consecutive":
        return _consecutive_met(facts, params)
    if kind == "event_result":
        matched = sum(1 for event in _events_for(facts) if _event_ok(event, params))
        return matched >= int(params.get("times") or 1)
    return False


def threshold_for(kind: str, params: dict) -> int:
    """Single number kept on the row for older readers."""
    for key in ("count", "rating", "times", "wins", "years", "min_clubs", "place", "overall"):
        if key in params and isinstance(params[key], int):
            return int(params[key])
    return 1
