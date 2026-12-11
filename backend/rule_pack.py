"""
FILE GUIDE — shared on-field rule pack (SIM-293 / SIM-301)
=========================================================
One pack covers innings, DH, whether pitchers also hit, extra-inning ghost
runners (a chain of bases by inning), mercy (a chain of run leads), what
happens when a game is still tied after a chosen inning, plus SIM-301 roster
limits, count settings, pitching-change rules, drop-third-strike, and defense
shapes.

Leagues store the pack on their columns. Tournaments and the world store the
same shape as JSON. Saved presets live on the world row.

Resolution for a game: tournament overrides, then the league pack, then world
defaults. A missing tournament pack does not override.

SIM-301 defaults (0 / false / banned / standard / total) leave existing leagues
playing as they do today until a commissioner changes a field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

from backend.models import League, Tournament, WorldMeta


class RulePackError(ValueError):
    """Invalid rule-pack field or unknown preset."""


ROSTER_LIMIT_MODES = frozenset({"split", "total"})
PITCHER_REENTRY_MODES = frozenset({"banned", "allowed"})
DEFENSE_SHAPES = frozenset({"standard", "four_outfield", "five_infield"})

# Defensive field slots by shape (P/C always separate; DH is batting-only).
# standard: 3 OF / 4 IF. four_outfield: 4 OF / 3 IF. five_infield: 2 OF / 5 IF.
DEFENSE_FIELD_SLOTS: dict[str, tuple[str, ...]] = {
    "standard": ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"),
    "four_outfield": ("C", "1B", "2B", "SS", "LF", "LCF", "RCF", "RF"),
    "five_infield": ("C", "1B", "2B", "3B", "SS", "4B", "LF", "RF"),
}


@dataclass(frozen=True)
class RulePack:
    """On-field rules shared by a league, a tournament, and the world."""

    regulation_innings: int = 9
    uses_dh: bool = True
    # When this is on together with the DH, the pitcher bats too (10-man lineup).
    pitchers_hit: bool = False
    extra_inning_ghost_runner: bool = False
    ghost_runner_from_inning: int = 10
    # (from_inning, bases). Later steps replace earlier ones once that inning starts.
    # Empty means the legacy single runner on second from ghost_runner_from_inning.
    ghost_steps: tuple[tuple[int, tuple[int, ...]], ...] = ()
    mercy_rule_enabled: bool = False
    mercy_rule_after_inning: int = 7
    mercy_rule_run_diff: int = 10
    mercy_walkoff: bool = True
    # (after_inning, run_diff). Later steps replace earlier ones. Empty uses the single pair above.
    mercy_steps: tuple[tuple[int, int], ...] = ()
    # 0 keeps the classic "play until someone leads, then a phantom run at the cap".
    tie_after_inning: int = 0
    # "play_on" ignores tie_after. "tie" ends tied. "replay" plays the game once more.
    tied_game_result: str = "play_on"

    # --- SIM-301: roster limits (0 = no rule) ---
    roster_limit_mode: str = "total"
    active_roster_min: int = 0
    active_roster_max: int = 0
    active_pitchers_min: int = 0
    active_pitchers_max: int = 0
    active_hitters_min: int = 0
    active_hitters_max: int = 0
    reserve_roster_max: int = 0

    # --- SIM-301: constant ballpark ---
    constant_ballpark: bool = False
    league_ballpark_id: int | None = None

    # --- SIM-301: count settings (one-roll PA scaled from 4/3 baseline) ---
    balls_for_walk: int = 4
    strikes_for_strikeout: int = 3

    # --- SIM-301: pitching-change rules (0 = off) ---
    max_pitches_per_game: int = 0
    min_batters_faced: int = 0
    pitcher_reentry: str = "banned"
    lose_dh_when_starter_leaves: bool = False

    # --- SIM-301: drop third strike / defense shape ---
    drop_third_strike: bool = False
    defense_shape: str = "standard"


RULE_PACK_FIELDS = frozenset(RulePack.__dataclass_fields__)
TIED_GAME_RESULTS = frozenset({"play_on", "tie", "replay"})

# Classic defaults match pre-pack league games (9 innings, DH, no ghost, no mercy).
def default_rule_pack() -> RulePack:
    return RulePack()


def _preset(**kwargs: Any) -> RulePack:
    return RulePack(**kwargs)


# UI writes these packs; ids stay stable for API callers.
PRESETS: dict[str, tuple[str, RulePack]] = {
    "mlb_2024": (
        "MLB 2024",
        _preset(
            regulation_innings=9,
            uses_dh=True,
            pitchers_hit=False,
            extra_inning_ghost_runner=True,
            ghost_runner_from_inning=10,
            ghost_steps=((10, (2,)),),
            mercy_rule_enabled=False,
        ),
    ),
    "amateur_7_mercy": (
        "Amateur 7-inning mercy",
        _preset(
            regulation_innings=7,
            uses_dh=True,
            pitchers_hit=False,
            extra_inning_ghost_runner=False,
            ghost_runner_from_inning=8,
            mercy_rule_enabled=True,
            mercy_rule_after_inning=5,
            mercy_rule_run_diff=10,
            mercy_steps=((5, 10),),
        ),
    ),
    "wbc_extras": (
        "WBC extra innings",
        _preset(
            regulation_innings=9,
            uses_dh=True,
            extra_inning_ghost_runner=True,
            ghost_runner_from_inning=11,
            ghost_steps=((11, (2,)),),
            mercy_rule_enabled=False,
        ),
    ),
    "extra_inning_ladder": (
        "Extra-inning ladder",
        _preset(
            regulation_innings=9,
            uses_dh=True,
            pitchers_hit=False,
            extra_inning_ghost_runner=True,
            ghost_runner_from_inning=10,
            ghost_steps=(
                (10, (1,)),
                (11, (2,)),
                (12, (3,)),
                (13, (1, 2)),
                (14, (2, 3)),
                (15, (1, 2, 3)),
            ),
            mercy_rule_enabled=True,
            mercy_rule_after_inning=3,
            mercy_rule_run_diff=20,
            mercy_steps=((3, 20), (4, 15), (6, 10), (7, 8)),
            tie_after_inning=15,
            tied_game_result="tie",
        ),
    ),
}


def pack_to_dict(pack: RulePack) -> dict[str, Any]:
    return {
        "regulation_innings": pack.regulation_innings,
        "uses_dh": pack.uses_dh,
        "pitchers_hit": pack.pitchers_hit,
        "extra_inning_ghost_runner": pack.extra_inning_ghost_runner,
        "ghost_runner_from_inning": pack.ghost_runner_from_inning,
        "ghost_steps": [
            {"from_inning": inning, "bases": list(bases)} for inning, bases in pack.ghost_steps
        ],
        "mercy_rule_enabled": pack.mercy_rule_enabled,
        "mercy_rule_after_inning": pack.mercy_rule_after_inning,
        "mercy_rule_run_diff": pack.mercy_rule_run_diff,
        "mercy_walkoff": pack.mercy_walkoff,
        "mercy_steps": [
            {"after_inning": after, "run_diff": diff} for after, diff in pack.mercy_steps
        ],
        "tie_after_inning": pack.tie_after_inning,
        "tied_game_result": pack.tied_game_result,
        "roster_limit_mode": pack.roster_limit_mode,
        "active_roster_min": pack.active_roster_min,
        "active_roster_max": pack.active_roster_max,
        "active_pitchers_min": pack.active_pitchers_min,
        "active_pitchers_max": pack.active_pitchers_max,
        "active_hitters_min": pack.active_hitters_min,
        "active_hitters_max": pack.active_hitters_max,
        "reserve_roster_max": pack.reserve_roster_max,
        "constant_ballpark": pack.constant_ballpark,
        "league_ballpark_id": pack.league_ballpark_id,
        "balls_for_walk": pack.balls_for_walk,
        "strikes_for_strikeout": pack.strikes_for_strikeout,
        "max_pitches_per_game": pack.max_pitches_per_game,
        "min_batters_faced": pack.min_batters_faced,
        "pitcher_reentry": pack.pitcher_reentry,
        "lose_dh_when_starter_leaves": pack.lose_dh_when_starter_leaves,
        "drop_third_strike": pack.drop_third_strike,
        "defense_shape": pack.defense_shape,
    }


def list_presets(saved: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Built-in presets, then commissioner-saved packs."""
    rows = [
        {"id": preset_id, "label": label, "custom": False, "pack": pack_to_dict(pack)}
        for preset_id, (label, pack) in PRESETS.items()
    ]
    for item in saved or []:
        if not isinstance(item, dict):
            continue
        preset_id = str(item.get("id") or "").strip()
        label = str(item.get("label") or "").strip()
        raw = item.get("pack")
        if not preset_id or not label or not isinstance(raw, dict):
            continue
        try:
            pack = overlay_pack(default_rule_pack(), raw)
        except RulePackError:
            continue
        rows.append({"id": preset_id, "label": label, "custom": True, "pack": pack_to_dict(pack)})
    return rows


def preset_pack(preset_id: str, *, saved: list[dict[str, Any]] | None = None) -> RulePack:
    key = str(preset_id or "").strip()
    row = PRESETS.get(key)
    if row is not None:
        return row[1]
    for item in saved or []:
        if isinstance(item, dict) and str(item.get("id") or "").strip() == key:
            raw = item.get("pack")
            if isinstance(raw, dict):
                return overlay_pack(default_rule_pack(), raw)
    known = ", ".join([*PRESETS, *[str(item.get("id")) for item in (saved or []) if isinstance(item, dict)]])
    raise RulePackError(f"Unknown rule pack preset. Choose one of: {known}.")


def saved_presets_from_meta(meta: WorldMeta | None) -> list[dict[str, Any]]:
    raw = getattr(meta, "saved_rule_presets", None) if meta is not None else None
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def new_saved_preset(label: str, pack: RulePack, existing: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a custom preset row. Ids stay unique against built-ins and saved rows."""
    clean = " ".join(str(label or "").split())
    if not clean:
        raise RulePackError("Preset name is required.")
    if len(clean) > 60:
        raise RulePackError("Preset name must be 60 characters or fewer.")
    slug = re.sub(r"[^a-z0-9]+", "_", clean.lower()).strip("_") or "custom"
    base = f"custom_{slug}"[:48]
    taken = set(PRESETS) | {str(item.get("id") or "") for item in existing}
    candidate = base
    suffix = 2
    while candidate in taken:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return {"id": candidate, "label": clean, "pack": pack_to_dict(pack)}


def _as_bool(value: object, *, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in {"1", "true", "yes", "on"}:
            return True
        if token in {"0", "false", "no", "off", ""}:
            return False
    raise RulePackError(f"{label} must be true or false.")


def _as_int(value: object, *, low: int, high: int, label: str) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise RulePackError(f"{label} must be an integer.") from exc
    if number < low or number > high:
        raise RulePackError(f"{label} must be between {low} and {high}.")
    return number


def _as_optional_int(value: object, *, low: int, high: int, label: str) -> int | None:
    if value is None or value == "":
        return None
    return _as_int(value, low=low, high=high, label=label)


def _parse_bases(value: object) -> tuple[int, ...]:
    if not isinstance(value, (list, tuple)) or not value:
        raise RulePackError("Each ghost step needs at least one base (1, 2, or 3).")
    bases: list[int] = []
    for item in value:
        try:
            base = int(item)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise RulePackError("Ghost bases must be 1, 2, or 3.") from exc
        if base not in (1, 2, 3):
            raise RulePackError("Ghost bases must be 1, 2, or 3.")
        if base not in bases:
            bases.append(base)
    return tuple(bases)


def _parse_ghost_steps(value: object) -> tuple[tuple[int, tuple[int, ...]], ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise RulePackError("ghost_steps must be a list.")
    steps: list[tuple[int, tuple[int, ...]]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise RulePackError("Each ghost step must be an object.")
        inning = _as_int(item.get("from_inning"), low=1, high=30, label=f"ghost step {index + 1} inning")
        steps.append((inning, _parse_bases(item.get("bases"))))
    return tuple(steps)


def _parse_mercy_steps(value: object) -> tuple[tuple[int, int], ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise RulePackError("mercy_steps must be a list.")
    steps: list[tuple[int, int]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise RulePackError("Each mercy step must be an object.")
        after = _as_int(item.get("after_inning"), low=1, high=21, label=f"mercy step {index + 1} inning")
        diff = _as_int(item.get("run_diff"), low=1, high=50, label=f"mercy step {index + 1} run differential")
        steps.append((after, diff))
    return tuple(steps)


def parse_rule_value(key: str, value: object) -> Any:
    """Validate one pack field."""
    if key not in RULE_PACK_FIELDS:
        raise RulePackError(f"Unknown rule pack field '{key}'.")
    if key in {
        "uses_dh",
        "pitchers_hit",
        "extra_inning_ghost_runner",
        "mercy_rule_enabled",
        "mercy_walkoff",
        "constant_ballpark",
        "lose_dh_when_starter_leaves",
        "drop_third_strike",
    }:
        return _as_bool(value, label=key)
    if key == "regulation_innings":
        return _as_int(value, low=3, high=21, label="regulation_innings")
    if key == "ghost_runner_from_inning":
        return _as_int(value, low=1, high=30, label="ghost_runner_from_inning")
    if key == "mercy_rule_after_inning":
        return _as_int(value, low=1, high=21, label="mercy_rule_after_inning")
    if key == "mercy_rule_run_diff":
        return _as_int(value, low=1, high=50, label="mercy_rule_run_diff")
    if key == "tie_after_inning":
        return _as_int(value, low=0, high=30, label="tie_after_inning")
    if key == "tied_game_result":
        token = str(value or "").strip().lower()
        if token not in TIED_GAME_RESULTS:
            raise RulePackError("tied_game_result must be play_on, tie, or replay.")
        return token
    if key == "ghost_steps":
        return _parse_ghost_steps(value)
    if key == "mercy_steps":
        return _parse_mercy_steps(value)
    if key == "roster_limit_mode":
        token = str(value or "").strip().lower()
        if token not in ROSTER_LIMIT_MODES:
            raise RulePackError("roster_limit_mode must be split or total.")
        return token
    if key in {
        "active_roster_min",
        "active_roster_max",
        "active_pitchers_min",
        "active_pitchers_max",
        "active_hitters_min",
        "active_hitters_max",
        "reserve_roster_max",
        "max_pitches_per_game",
        "min_batters_faced",
    }:
        return _as_int(value, low=0, high=200, label=key)
    if key == "league_ballpark_id":
        return _as_optional_int(value, low=1, high=10_000_000, label="league_ballpark_id")
    if key == "balls_for_walk":
        return _as_int(value, low=1, high=6, label="balls_for_walk")
    if key == "strikes_for_strikeout":
        return _as_int(value, low=1, high=5, label="strikes_for_strikeout")
    if key == "pitcher_reentry":
        token = str(value or "").strip().lower()
        if token not in PITCHER_REENTRY_MODES:
            raise RulePackError("pitcher_reentry must be banned or allowed.")
        return token
    if key == "defense_shape":
        token = str(value or "").strip().lower()
        if token not in DEFENSE_SHAPES:
            raise RulePackError("defense_shape must be standard, four_outfield, or five_infield.")
        return token
    raise RulePackError(f"Unknown rule pack field '{key}'.")


def stored_rule_value(key: str, value: Any) -> Any:
    """JSON-safe value for a league column or a stored pack."""
    if key == "ghost_steps":
        return [{"from_inning": inning, "bases": list(bases)} for inning, bases in value]
    if key == "mercy_steps":
        return [{"after_inning": after, "run_diff": diff} for after, diff in value]
    return value


def overlay_pack(base: RulePack, raw: dict[str, Any] | None) -> RulePack:
    """Apply only keys present in ``raw``. Unknown keys are ignored."""
    if not raw:
        return base
    updates: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in RULE_PACK_FIELDS:
            continue
        if value is None and key != "league_ballpark_id":
            continue
        updates[key] = parse_rule_value(key, value)
    if not updates:
        return base
    pack = replace(base, **updates)
    if pack.constant_ballpark and pack.league_ballpark_id is None:
        raise RulePackError("league_ballpark_id is required when constant_ballpark is on.")
    return pack


def coerce_stored_rule_pack(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate a partial tournament override. Empty input means inherit."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise RulePackError("rule_pack must be an object.")
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in RULE_PACK_FIELDS:
            continue
        if value is None and key != "league_ballpark_id":
            continue
        cleaned[key] = stored_rule_value(key, parse_rule_value(key, value))
    if not cleaned:
        return None
    # Validate constant-park pairing on the merged view of known keys only.
    if cleaned.get("constant_ballpark") and cleaned.get("league_ballpark_id") is None:
        raise RulePackError("league_ballpark_id is required when constant_ballpark is on.")
    return cleaned


def _steps_or_empty(key: str, raw: object) -> Any:
    if not raw:
        return ()
    try:
        return parse_rule_value(key, raw)
    except RulePackError:
        return ()


def _safe_mode(value: object, allowed: frozenset[str], default: str) -> str:
    token = str(value or "").strip().lower()
    return token if token in allowed else default


def _safe_int(value: object, default: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def pack_from_league(league: League | None) -> RulePack:
    if league is None:
        return default_rule_pack()
    park_raw = getattr(league, "league_ballpark_id", None)
    try:
        park_id = int(park_raw) if park_raw is not None else None
    except (TypeError, ValueError):
        park_id = None
    return RulePack(
        regulation_innings=int(getattr(league, "regulation_innings", 9) or 9),
        uses_dh=bool(getattr(league, "uses_dh", True)),
        pitchers_hit=bool(getattr(league, "pitchers_hit", False)),
        extra_inning_ghost_runner=bool(getattr(league, "extra_inning_ghost_runner", False)),
        ghost_runner_from_inning=int(getattr(league, "ghost_runner_from_inning", 10) or 10),
        ghost_steps=_steps_or_empty("ghost_steps", getattr(league, "ghost_steps", None)),
        mercy_rule_enabled=bool(getattr(league, "mercy_rule_enabled", False)),
        mercy_rule_after_inning=int(getattr(league, "mercy_rule_after_inning", 7) or 7),
        mercy_rule_run_diff=int(getattr(league, "mercy_rule_run_diff", 10) or 10),
        mercy_walkoff=bool(getattr(league, "mercy_walkoff", True)),
        mercy_steps=_steps_or_empty("mercy_steps", getattr(league, "mercy_steps", None)),
        tie_after_inning=int(getattr(league, "tie_after_inning", 0) or 0),
        tied_game_result=str(getattr(league, "tied_game_result", None) or "play_on"),
        roster_limit_mode=_safe_mode(getattr(league, "roster_limit_mode", None), ROSTER_LIMIT_MODES, "total"),
        active_roster_min=_safe_int(getattr(league, "active_roster_min", 0), 0),
        active_roster_max=_safe_int(getattr(league, "active_roster_max", 0), 0),
        active_pitchers_min=_safe_int(getattr(league, "active_pitchers_min", 0), 0),
        active_pitchers_max=_safe_int(getattr(league, "active_pitchers_max", 0), 0),
        active_hitters_min=_safe_int(getattr(league, "active_hitters_min", 0), 0),
        active_hitters_max=_safe_int(getattr(league, "active_hitters_max", 0), 0),
        reserve_roster_max=_safe_int(getattr(league, "reserve_roster_max", 0), 0),
        constant_ballpark=bool(getattr(league, "constant_ballpark", False)),
        league_ballpark_id=park_id,
        balls_for_walk=_safe_int(getattr(league, "balls_for_walk", 4), 4) or 4,
        strikes_for_strikeout=_safe_int(getattr(league, "strikes_for_strikeout", 3), 3) or 3,
        max_pitches_per_game=_safe_int(getattr(league, "max_pitches_per_game", 0), 0),
        min_batters_faced=_safe_int(getattr(league, "min_batters_faced", 0), 0),
        pitcher_reentry=_safe_mode(getattr(league, "pitcher_reentry", None), PITCHER_REENTRY_MODES, "banned"),
        lose_dh_when_starter_leaves=bool(getattr(league, "lose_dh_when_starter_leaves", False)),
        drop_third_strike=bool(getattr(league, "drop_third_strike", False)),
        defense_shape=_safe_mode(getattr(league, "defense_shape", None), DEFENSE_SHAPES, "standard"),
    )


def pack_from_world(meta: WorldMeta | None) -> RulePack:
    raw = getattr(meta, "rule_pack", None) if meta is not None else None
    if not isinstance(raw, dict) or not raw:
        return default_rule_pack()
    return overlay_pack(default_rule_pack(), raw)


def apply_pack_to_league(league: League, pack: RulePack) -> None:
    """Write the pack onto league columns."""
    data = pack_to_dict(pack)
    for key, value in data.items():
        setattr(league, key, value)


def ghost_bases_for_inning(pack: RulePack, inning: int) -> tuple[int, ...]:
    """Bases that get an automatic runner this inning. Empty means none."""
    if not pack.extra_inning_ghost_runner:
        return ()
    if pack.ghost_steps:
        chosen: tuple[int, ...] = ()
        for from_inning, bases in pack.ghost_steps:
            if inning >= from_inning:
                chosen = bases
        return chosen
    if inning >= pack.ghost_runner_from_inning:
        return (2,)
    return ()


def mercy_run_diff_for_inning(pack: RulePack, inning: int) -> int | None:
    """Run lead that ends the game after this inning, or None if mercy does not apply yet."""
    if not pack.mercy_rule_enabled:
        return None
    if pack.mercy_steps:
        chosen: int | None = None
        for after, diff in pack.mercy_steps:
            if inning >= after:
                chosen = diff
        return chosen
    if inning >= pack.mercy_rule_after_inning:
        return pack.mercy_rule_run_diff
    return None


def field_slots_for_shape(shape: str | None) -> tuple[str, ...]:
    """Defensive slots (excluding P) for a commissioner-chosen defense shape."""
    token = str(shape or "standard").strip().lower()
    return DEFENSE_FIELD_SLOTS.get(token, DEFENSE_FIELD_SLOTS["standard"])


def count_outcome_scales(pack: RulePack) -> tuple[float, float]:
    """Walk and K multipliers so 4-ball / 3-strike defaults match today's rates."""
    balls = max(1, int(pack.balls_for_walk or 4))
    strikes = max(1, int(pack.strikes_for_strikeout or 3))
    return (4.0 / float(balls), 3.0 / float(strikes))


def resolve_rule_pack(
    *,
    world: RulePack | None = None,
    league: RulePack | None = None,
    tournament_pack: dict[str, Any] | None = None,
) -> RulePack:
    """Tournament keys win, then the full league pack, then world defaults."""
    pack = world if world is not None else default_rule_pack()
    if league is not None:
        pack = league
    if tournament_pack:
        pack = overlay_pack(pack, tournament_pack)
    return pack


def resolve_game_rule_pack(db, game, league: League | None) -> RulePack:
    """Rules for one game. A dummy league (id 0) is not a league override."""
    meta = db.get(WorldMeta, 1)
    pack = pack_from_world(meta)
    real_league = league if getattr(league, "id", None) else None
    tournament: Tournament | None = None
    tournament_id = getattr(game, "tournament_id", None)
    if tournament_id:
        tournament = db.get(Tournament, int(tournament_id))
        if real_league is None and tournament is not None and tournament.league_id:
            real_league = db.get(League, tournament.league_id)
    if real_league is not None:
        pack = pack_from_league(real_league)
    stored = getattr(tournament, "rule_pack", None) if tournament is not None else None
    if isinstance(stored, dict) and stored:
        pack = overlay_pack(pack, stored)
    return pack


_EXPLICIT_CREATE_KEYS = (
    "uses_dh",
    "pitchers_hit",
    "regulation_innings",
    "extra_inning_ghost_runner",
    "ghost_runner_from_inning",
    "ghost_steps",
    "mercy_rule_enabled",
    "mercy_rule_after_inning",
    "mercy_rule_run_diff",
    "mercy_walkoff",
    "mercy_steps",
    "tie_after_inning",
    "tied_game_result",
    "roster_limit_mode",
    "active_roster_min",
    "active_roster_max",
    "active_pitchers_min",
    "active_pitchers_max",
    "active_hitters_min",
    "active_hitters_max",
    "reserve_roster_max",
    "constant_ballpark",
    "league_ballpark_id",
    "balls_for_walk",
    "strikes_for_strikeout",
    "max_pitches_per_game",
    "min_batters_faced",
    "pitcher_reentry",
    "lose_dh_when_starter_leaves",
    "drop_third_strike",
    "defense_shape",
)


def league_rules_from_create_payload(db, payload: dict[str, Any]) -> RulePack:
    """New leagues copy the world pack unless the payload sets rules or a preset."""
    meta = db.get(WorldMeta, 1) if db is not None else None
    saved = saved_presets_from_meta(meta)
    if payload.get("rule_pack_preset"):
        return preset_pack(str(payload["rule_pack_preset"]), saved=saved)
    world = pack_from_world(meta)
    raw: dict[str, Any] = {}
    nested = payload.get("rule_pack")
    if isinstance(nested, dict):
        raw.update(nested)
    for key in _EXPLICIT_CREATE_KEYS:
        if key in payload and payload[key] is not None:
            raw[key] = payload[key]
    if not raw:
        return world
    return overlay_pack(world, raw)


def tournament_rule_pack_from_payload(payload: dict[str, Any], *, saved: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Preset stores a full pack. ``rule_pack: null`` clears the tournament override."""
    if payload.get("rule_pack_preset"):
        return pack_to_dict(preset_pack(str(payload["rule_pack_preset"]), saved=saved))
    raw = payload.get("rule_pack")
    if raw is None:
        return None
    return coerce_stored_rule_pack(raw)
