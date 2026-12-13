"""
FILE GUIDE — free-agency player preferences and utility (SIM-514/516)
====================================================================
What this file does:
    Defines the per-player preference profile (weights + hard/soft nos),
    generates randomized defaults, backfills old players, and evaluates
    offer utility for SIM-516 signing decisions (vetoes, soft penalties,
    weighted component scores, preferred-id bonuses).

Who calls it:
    - Player creation paths (seed, development, youth, roster fill, authoring)
      assign defaults as players are made.
    - free_agency.py backfills unsigned players and scores offers at sign time.
    - database.py adds the JSON column on old saves.

Out of scope (child stories):
    - Club offer persistence / payroll bands (SIM-515 owns the model).
    - "Why signed" UI (SIM-518).

Hard nos are absolute vetoes; soft nos subtract fixed reason-coded penalties.
Persistence is a JSON dict on Player.fa_preferences.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

WEIGHT_KEYS: tuple[str, ...] = (
    "hometown",
    "money",
    "years",
    "aav",
    "league_prestige",
    "culture",
)
# Old saves stored this ranking share as ``location``. Readers map it onto
# Culture so existing preference profiles still load.
_LEGACY_LOCATION_WEIGHT = "location"
CULTURE_TROPHY_HALF = 4.0
# SIM-557: current-season overall at or above this band is a star.
STAR_OVERALL = 70
_EQUAL_WEIGHT = 1.0 / len(WEIGHT_KEYS)


def is_star_overall(overall: Any) -> bool:
    """True when current-season overall is in the star band (70+)."""
    value = _as_int(overall)
    return value is not None and value >= STAR_OVERALL


def scoring_weights_for_overall(
    weights: PreferenceWeights,
    overall: Any = None,
) -> PreferenceWeights:
    """Scale prestige and Culture at scoring time. Stored profiles stay unchanged.

    Ordinary players keep their mixed weights. Stars care most about top
    leagues and trophy clubs: prestige and Culture rise with overall, and
    money / AAV cannot outrank those two shares.
    """
    normalized = weights.normalized()
    if not is_star_overall(overall):
        return normalized
    ov = min(99, max(STAR_OVERALL, int(_as_int(overall) or STAR_OVERALL)))
    scale = 1.75 + (ov - STAR_OVERALL) / 20.0
    raw = normalized.to_dict()
    raw["league_prestige"] *= scale
    raw["culture"] *= scale
    cap = min(raw["league_prestige"], raw["culture"])
    # Keep money in the mix, but strictly behind prestige and Culture.
    raw["money"] = min(raw["money"], cap * 0.92)
    raw["aav"] = min(raw["aav"], cap * 0.92)
    return PreferenceWeights.from_mapping(raw)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _id_tuple(value: Any) -> tuple[int, ...]:
    if not isinstance(value, (list, tuple, set, frozenset)):
        return ()
    ids = {_as_int(item) for item in value}
    return tuple(sorted(item for item in ids if item is not None))


def _text_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple, set, frozenset)):
        return ()
    texts = {str(item).strip() for item in value if str(item).strip()}
    return tuple(sorted(texts))


def _ordered_years(low: int | None, high: int | None) -> tuple[int | None, int | None]:
    if low is not None and high is not None and low > high:
        return high, low
    return low, high


@dataclass(frozen=True)
class PreferenceWeights:
    """Relative importance of each offer dimension; values sum to 1."""

    hometown: float = _EQUAL_WEIGHT
    money: float = _EQUAL_WEIGHT
    years: float = _EQUAL_WEIGHT
    aav: float = _EQUAL_WEIGHT
    league_prestige: float = _EQUAL_WEIGHT
    culture: float = _EQUAL_WEIGHT

    def normalized(self) -> "PreferenceWeights":
        raw = {key: max(0.0, _as_float(getattr(self, key))) for key in WEIGHT_KEYS}
        total = sum(raw.values())
        if total <= 0:
            return PreferenceWeights()
        return PreferenceWeights(**{key: raw[key] / total for key in WEIGHT_KEYS})

    def to_dict(self) -> dict[str, float]:
        normalized = self.normalized()
        return {key: float(getattr(normalized, key)) for key in WEIGHT_KEYS}

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "PreferenceWeights":
        if not isinstance(raw, Mapping):
            return cls()
        values = {}
        for key in WEIGHT_KEYS:
            if key == "culture":
                raw_value = raw.get("culture")
                if raw_value is None:
                    raw_value = raw.get(_LEGACY_LOCATION_WEIGHT)
                values[key] = max(0.0, _as_float(raw_value, _EQUAL_WEIGHT))
            else:
                values[key] = max(0.0, _as_float(raw.get(key), _EQUAL_WEIGHT))
        return cls(**values).normalized()


@dataclass(frozen=True)
class PreferenceNos:
    """Hard vetoes or soft dislikes.

    ``team_ids`` / ``nation_ids`` / ``regions`` are explicit exclusions.
    The ``hometown_*`` and ``home_region`` flags exclude the player's own
    geography. Bounds are inclusive. A ``None`` bound means no limit.
    """

    team_ids: tuple[int, ...] = ()
    nation_ids: tuple[int, ...] = ()
    regions: tuple[str, ...] = ()
    hometown_team: bool = False
    hometown_nation: bool = False
    home_region: bool = False
    no_location_change: bool = False
    min_prestige: int | None = None
    min_years: int | None = None
    max_years: int | None = None
    min_aav: int | None = None
    max_aav: int | None = None
    min_total: int | None = None
    max_total: int | None = None

    @property
    def is_empty(self) -> bool:
        return not any(
            (
                self.team_ids,
                self.nation_ids,
                self.regions,
                self.hometown_team,
                self.hometown_nation,
                self.home_region,
                self.no_location_change,
                self.min_prestige is not None,
                self.min_years is not None,
                self.max_years is not None,
                self.min_aav is not None,
                self.max_aav is not None,
                self.min_total is not None,
                self.max_total is not None,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "team_ids": list(self.team_ids),
            "nation_ids": list(self.nation_ids),
            "regions": list(self.regions),
            "hometown_team": bool(self.hometown_team),
            "hometown_nation": bool(self.hometown_nation),
            "home_region": bool(self.home_region),
            "no_location_change": bool(self.no_location_change),
            "min_prestige": self.min_prestige,
            "min_years": self.min_years,
            "max_years": self.max_years,
            "min_aav": self.min_aav,
            "max_aav": self.max_aav,
            "min_total": self.min_total,
            "max_total": self.max_total,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "PreferenceNos":
        if not isinstance(raw, Mapping):
            return cls()
        min_prestige = _as_int(raw.get("min_prestige", raw.get("min_league_prestige")))
        if min_prestige is not None:
            min_prestige = max(1, min(10, min_prestige))
        min_years, max_years = _ordered_years(
            _as_int(raw.get("min_years")), _as_int(raw.get("max_years"))
        )
        min_aav, max_aav = _ordered_years(
            _as_int(raw.get("min_aav")), _as_int(raw.get("max_aav"))
        )
        min_total, max_total = _ordered_years(
            _as_int(raw.get("min_total")), _as_int(raw.get("max_total"))
        )
        return cls(
            team_ids=_id_tuple(raw.get("team_ids")),
            nation_ids=_id_tuple(raw.get("nation_ids")),
            regions=_text_tuple(raw.get("regions")),
            hometown_team=_as_bool(raw.get("hometown_team")),
            hometown_nation=_as_bool(raw.get("hometown_nation")),
            home_region=_as_bool(raw.get("home_region")),
            no_location_change=_as_bool(raw.get("no_location_change")),
            min_prestige=min_prestige,
            min_years=min_years,
            max_years=max_years,
            min_aav=min_aav,
            max_aav=max_aav,
            min_total=min_total,
            max_total=max_total,
        )


@dataclass(frozen=True)
class PlayerPreferences:
    """Complete FA preference profile stored on ``Player.fa_preferences``."""

    weights: PreferenceWeights = field(default_factory=PreferenceWeights)
    hard_nos: PreferenceNos = field(default_factory=PreferenceNos)
    soft_nos: PreferenceNos = field(default_factory=PreferenceNos)
    location_care: bool = False
    preferred_team_ids: tuple[int, ...] = ()
    preferred_nation_ids: tuple[int, ...] = ()
    preferred_regions: tuple[str, ...] = ()

    @property
    def has_hard_nos(self) -> bool:
        return not self.hard_nos.is_empty

    @property
    def has_soft_nos(self) -> bool:
        return not self.soft_nos.is_empty

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "weights": self.weights.to_dict(),
            "hard_nos": self.hard_nos.to_dict(),
            "soft_nos": self.soft_nos.to_dict(),
            "location_care": bool(self.location_care),
            "preferred_team_ids": list(self.preferred_team_ids),
            "preferred_nation_ids": list(self.preferred_nation_ids),
            "preferred_regions": list(self.preferred_regions),
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> "PlayerPreferences":
        if not isinstance(raw, Mapping):
            return cls()
        # Accept a bare weight mapping too, which keeps the reader tolerant of
        # early/hand-authored payloads.
        weights_raw = raw.get("weights")
        if not isinstance(weights_raw, Mapping):
            weights_raw = raw
        return cls(
            weights=PreferenceWeights.from_mapping(weights_raw),
            hard_nos=PreferenceNos.from_mapping(raw.get("hard_nos")),
            soft_nos=PreferenceNos.from_mapping(raw.get("soft_nos")),
            location_care=_as_bool(raw.get("location_care")),
            preferred_team_ids=_id_tuple(raw.get("preferred_team_ids")),
            preferred_nation_ids=_id_tuple(raw.get("preferred_nation_ids")),
            preferred_regions=_text_tuple(raw.get("preferred_regions")),
        )


def fork_rng(rng: random.Random | None) -> random.Random | None:
    """Copy ``rng`` state so preference rolls do not perturb the sim's RNG stream.

    Creation code passes its seeded RNG through here. The main sequence keeps
    producing the same names/skills as before, while the preference profile is
    still fully determined by the same seed. ``None`` stays unseeded.
    """
    if rng is None:
        return None
    fork = random.Random()
    fork.setstate(rng.getstate())
    return fork


def _pick_one(rng: random.Random, values: tuple[int, ...] | tuple[str, ...], chance: float):
    if values and rng.random() < chance:
        return values[rng.randrange(len(values))]
    return None


def _money_bound(rng: random.Random, chance: float, low: int, high: int) -> int | None:
    if rng.random() >= chance:
        return None
    steps = max(1, (high - low) // 500_000)
    return int(low + rng.randrange(steps + 1) * 500_000)


def _year_bounds(rng: random.Random, chance: float) -> tuple[int | None, int | None]:
    if rng.random() >= chance:
        return None, None
    low = rng.randint(1, 4)
    high = rng.randint(low, 8)
    return low, high


def generate_preferences(
    rng: random.Random | None = None,
    *,
    team_ids: tuple[int, ...] = (),
    nation_ids: tuple[int, ...] = (),
    regions: tuple[str, ...] = (),
) -> PlayerPreferences:
    """Roll a sensible randomized profile. Same seed → same profile.

    Context id/region pools are optional. Hometown flags can always be rolled;
    explicit ids are only used when the caller supplies them.
    """
    rng = rng or random.Random()
    location_care = rng.random() < 0.38

    raw_weights = {key: rng.uniform(0.08, 1.0) for key in WEIGHT_KEYS}
    if location_care:
        raw_weights["culture"] *= 1.8
    else:
        raw_weights["culture"] *= 0.55
    weights = PreferenceWeights.from_mapping(raw_weights)

    team_ids = tuple(sorted({int(value) for value in team_ids}))
    nation_ids = tuple(sorted({int(value) for value in nation_ids}))
    regions = tuple(sorted({str(value).strip() for value in regions if str(value).strip()}))

    hard_min_years, hard_max_years = _year_bounds(rng, 0.18)
    hard_min_aav, hard_max_aav = _ordered_years(
        _money_bound(rng, 0.16, 1_000_000, 20_000_000),
        _money_bound(rng, 0.12, 5_000_000, 40_000_000),
    )
    hard_min_total, hard_max_total = _ordered_years(
        _money_bound(rng, 0.12, 2_000_000, 60_000_000),
        _money_bound(rng, 0.10, 10_000_000, 160_000_000),
    )
    hard = PreferenceNos(
        team_ids=tuple(
            value
            for value in (_pick_one(rng, team_ids, 0.06),) if value is not None
        ),
        nation_ids=tuple(
            value
            for value in (_pick_one(rng, nation_ids, 0.08),) if value is not None
        ),
        regions=tuple(
            value for value in (_pick_one(rng, regions, 0.06),) if value is not None
        ),
        hometown_team=rng.random() < 0.04,
        hometown_nation=rng.random() < 0.07,
        home_region=rng.random() < 0.04,
        no_location_change=rng.random() < 0.03,
        min_prestige=rng.randint(6, 9) if rng.random() < 0.18 else None,
        min_years=hard_min_years,
        max_years=hard_max_years,
        min_aav=hard_min_aav,
        max_aav=hard_max_aav,
        min_total=hard_min_total,
        max_total=hard_max_total,
    )

    soft_min_years, soft_max_years = _year_bounds(rng, 0.42)
    soft_min_aav, soft_max_aav = _ordered_years(
        _money_bound(rng, 0.35, 500_000, 12_000_000),
        _money_bound(rng, 0.25, 5_000_000, 30_000_000),
    )
    soft_min_total, soft_max_total = _ordered_years(
        _money_bound(rng, 0.28, 1_000_000, 40_000_000),
        _money_bound(rng, 0.22, 10_000_000, 120_000_000),
    )
    soft = PreferenceNos(
        team_ids=tuple(
            value
            for value in (_pick_one(rng, team_ids, 0.16),) if value is not None
        ),
        nation_ids=tuple(
            value
            for value in (_pick_one(rng, nation_ids, 0.18),) if value is not None
        ),
        regions=tuple(
            value for value in (_pick_one(rng, regions, 0.18),) if value is not None
        ),
        hometown_team=rng.random() < 0.08,
        hometown_nation=rng.random() < 0.12,
        home_region=rng.random() < 0.10,
        no_location_change=rng.random() < 0.10,
        min_prestige=rng.randint(3, 7) if rng.random() < 0.45 else None,
        min_years=soft_min_years,
        max_years=soft_max_years,
        min_aav=soft_min_aav,
        max_aav=soft_max_aav,
        min_total=soft_min_total,
        max_total=soft_max_total,
    )
    # Always leave a real distinction between veto and preference payloads.
    if hard == soft:
        soft = replace(soft, min_years=1 if soft.min_years != 1 else 2)

    preferred_team_ids: tuple[int, ...] = ()
    preferred_nation_ids: tuple[int, ...] = ()
    preferred_regions: tuple[str, ...] = ()
    if location_care:
        if team_ids and rng.random() < 0.35:
            preferred_team_ids = (team_ids[rng.randrange(len(team_ids))],)
        if nation_ids and rng.random() < 0.40:
            preferred_nation_ids = (nation_ids[rng.randrange(len(nation_ids))],)
        if regions and rng.random() < 0.50:
            preferred_regions = (regions[rng.randrange(len(regions))],)

    return PlayerPreferences(
        weights=weights,
        hard_nos=hard,
        soft_nos=soft,
        location_care=location_care,
        preferred_team_ids=preferred_team_ids,
        preferred_nation_ids=preferred_nation_ids,
        preferred_regions=preferred_regions,
    )


def _stored_profile(raw: Any) -> PlayerPreferences | None:
    if isinstance(raw, PlayerPreferences):
        return raw
    if not isinstance(raw, Mapping) or not raw:
        return None
    if not any(
        key in raw
        for key in (
            "weights",
            "hard_nos",
            "soft_nos",
            "location_care",
            "preferred_team_ids",
            "preferred_nation_ids",
            "preferred_regions",
            *WEIGHT_KEYS,
            _LEGACY_LOCATION_WEIGHT,
        )
    ):
        return None
    return PlayerPreferences.from_mapping(raw)


def map_legacy_fa_preferences(raw: Any) -> Any:
    """Return preference JSON with a stored location weight shown as Culture.

    Other preference fields are left intact. This is a read-time mapping so
    old saves still load; it does not rewrite the save by itself.
    """
    if not isinstance(raw, Mapping):
        return raw
    mapped = dict(raw)
    weights = mapped.get("weights")
    if isinstance(weights, Mapping):
        next_weights = dict(weights)
        if next_weights.get("culture") is None and _LEGACY_LOCATION_WEIGHT in next_weights:
            next_weights["culture"] = next_weights[_LEGACY_LOCATION_WEIGHT]
        next_weights.pop(_LEGACY_LOCATION_WEIGHT, None)
        mapped["weights"] = next_weights
    return mapped


def _identity_material(player: Any) -> str:
    return "|".join(
        str(getattr(player, field_name, None) or "")
        for field_name in ("id", "name", "birth_date", "nation_id", "team_id", "position")
    )


def _identity_seed(player: Any) -> int:
    digest = hashlib.sha256(_identity_material(player).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _identity_rng(player: Any) -> random.Random:
    """Stable fallback seed so an unseeded legacy backfill is repeatable."""
    return random.Random(_identity_seed(player))


def _rng_for_player(player: Any, rng: random.Random | None) -> random.Random:
    """Fork a supplied RNG, then mix in identity so each backfill differs.

    This never advances the caller's RNG, and the same seed + player identity
    always produces the same profile regardless of query/iteration order.
    """
    if rng is None:
        return _identity_rng(player)
    fork = fork_rng(rng)
    assert fork is not None
    seed = int(fork.getrandbits(64)) ^ _identity_seed(player)
    return random.Random(seed)


def ensure_player_preferences(
    player: Any,
    *,
    rng: random.Random | None = None,
) -> PlayerPreferences:
    """Return a player's stored profile, creating and attaching it if missing.

    Missing/legacy data is generated once. Callers decide whether to flush or
    commit. Passing the same seeded RNG and a fresh player yields the same
    profile; without an RNG, a stable identity seed is used so repeated reads
    of an old save do not keep changing the answer.
    """
    existing = _stored_profile(getattr(player, "fa_preferences", None))
    if existing is not None:
        return existing
    profile = generate_preferences(_rng_for_player(player, rng))
    player.fa_preferences = profile.to_dict()
    return profile


def preferences_for_player(
    player: Any,
    *,
    rng: random.Random | None = None,
) -> PlayerPreferences:
    """Alias used by readers/serializers."""
    return ensure_player_preferences(player, rng=rng)


def preferences_to_dict(profile: PlayerPreferences) -> dict[str, Any]:
    return profile.to_dict()


def preferences_from_dict(raw: Mapping[str, Any] | None) -> PlayerPreferences:
    return PlayerPreferences.from_mapping(raw)


def backfill_player_preferences(
    db: Session,
    *,
    rng: random.Random | None = None,
    only_missing: bool = True,
) -> int:
    """Attach preferences to players and flush. Returns how many changed.

    ``only_missing=False`` rerolls every player and is intended for explicit
    commissioner/debug operations, not normal reads.
    """
    from backend.models import Player

    changed = 0
    for player in db.scalars(select(Player).order_by(Player.id)).all():
        if only_missing and _stored_profile(getattr(player, "fa_preferences", None)) is not None:
            continue
        if only_missing:
            ensure_player_preferences(player, rng=rng)
        else:
            player.fa_preferences = generate_preferences(
                _rng_for_player(player, rng)
            ).to_dict()
        changed += 1
    if changed:
        db.flush()
    return changed


# ---------------------------------------------------------------------------
# SIM-516 — geography + offer utility evaluation
# ---------------------------------------------------------------------------

SOFT_PENALTY = {
    "geography": 0.30,
    "prestige_years": 0.20,
    "money": 0.25,
}
SOFT_PENALTY_CAP = 0.75
PREFERRED_BONUS = 0.05
PREFERRED_BONUS_CAP = 0.15
_NEG_INF = float("-inf")


@dataclass(frozen=True)
class GeographyContext:
    """Shared hometown/location signals for vetoes and component scores."""

    player_nation_id: int | None
    player_region: str | None
    player_continent: str | None
    birth_city: str | None
    team_id: int
    team_nation_id: int | None
    team_city: str | None
    league_region: str | None
    league_prestige: int
    is_hometown_team: bool
    is_hometown_nation: bool
    is_home_region: bool
    location_changed: bool
    club_win_pct: float = 0.0
    trophy_count: int = 0


@dataclass(frozen=True)
class UtilityBreakdown:
    """Result of scoring one club offer against one player's preferences."""

    vetoed: bool
    veto_reasons: tuple[str, ...]
    soft_penalty: float
    soft_reasons: tuple[str, ...]
    components: dict[str, float]
    bonuses: float
    utility: float
    offer: Any  # NormalizedOffer; typed loosely to avoid a circular import

    def to_payload(self) -> dict[str, Any]:
        return {
            "score": None if self.vetoed else float(self.utility),
            "components": {key: float(self.components.get(key, 0.0)) for key in WEIGHT_KEYS},
            "soft_penalty": float(self.soft_penalty),
            "soft_reasons": list(self.soft_reasons),
            "veto_reasons": list(self.veto_reasons),
            "bonuses": float(self.bonuses),
            "vetoed": bool(self.vetoed),
        }


def _norm_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text.casefold() if text else None


def _clamp01(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def _fit_in_bounds(value: int, low: int | None, high: int | None) -> float:
    """1.0 inside [low, high]; tapers outside. Open ends use a soft scale."""
    if low is None and high is None:
        return 0.55
    if low is not None and high is not None:
        if low <= value <= high:
            return 1.0
        if value < low:
            span = max(1, low)
            return _clamp01(1.0 - (low - value) / span)
        span = max(1, high)
        return _clamp01(1.0 - (value - high) / span)
    if low is not None:
        if value >= low:
            return 1.0
        span = max(1, low)
        return _clamp01(1.0 - (low - value) / span)
    assert high is not None
    if value <= high:
        return 1.0
    span = max(1, high)
    return _clamp01(1.0 - (value - high) / span)


def _nation_by_country(db: Session, country: str | None) -> Any | None:
    from sqlalchemy import func

    from backend.models import Nation

    if not country or not str(country).strip():
        return None
    name = str(country).strip()
    cached = db.info.get("fa_geo")
    if isinstance(cached, dict):
        found = cached.get("nations_by_country", {}).get(name.casefold())
        if found is not None:
            return found
    nation = db.scalar(select(Nation).where(Nation.name == name))
    if nation is not None:
        return nation
    # Case-insensitive fallback for test/seed spelling drift.
    return db.scalar(select(Nation).where(func.lower(Nation.name) == name.casefold()))


def culture_score(win_pct: float, trophy_count: int) -> float:
    """Rank a club by overall win% and trophy-case count.

    Win% is already 0–1. Trophies use diminishing returns so more trophies
    always rank at least as well, without inventing a second trophy total.
    """
    win_component = _clamp01(float(win_pct or 0.0))
    trophies = max(0, int(trophy_count or 0))
    trophy_component = trophies / (trophies + CULTURE_TROPHY_HALF)
    return _clamp01(0.5 * win_component + 0.5 * trophy_component)


def club_culture_inputs(db: Session, team_id: int) -> tuple[float, int]:
    """Overall win% and trophy-case count from the existing team profile."""
    cache = db.info.get("fa_culture")
    if not isinstance(cache, dict):
        cache = {}
        db.info["fa_culture"] = cache
    cached = cache.get(int(team_id))
    if isinstance(cached, tuple) and len(cached) == 2:
        return float(cached[0]), int(cached[1])

    from backend.team_profile import build_team_profile

    profile = build_team_profile(db, int(team_id)) or {}
    stat_boxes = profile.get("stat_boxes") if isinstance(profile.get("stat_boxes"), dict) else {}
    record = None
    for key in ("all_time_record", "career_record", "current_record"):
        candidate = stat_boxes.get(key)
        if isinstance(candidate, dict) and candidate.get("win_pct") is not None:
            record = candidate
            break
    win_pct = _clamp01(_as_float(record.get("win_pct") if record else 0.0))
    trophies = profile.get("trophy_case")
    trophy_count = len(trophies) if isinstance(trophies, list) else 0
    total = stat_boxes.get("total_trophies")
    if isinstance(total, dict) and total.get("count") is not None:
        trophy_count = max(0, int(_as_int(total.get("count")) or 0))
    cache[int(team_id)] = (win_pct, trophy_count)
    return win_pct, trophy_count


def resolve_geography(
    db: Session,
    player: Any,
    team: Any,
    league: Any | None = None,
) -> GeographyContext:
    """One shared resolver for hometown signals and club culture inputs."""
    from backend.models import Nation, PlayerSeasonStats

    geo_cache = db.info.get("fa_geo") if isinstance(db.info.get("fa_geo"), dict) else None
    if geo_cache and getattr(player, "nation_id", None):
        player_nation = geo_cache.get("nations", {}).get(int(player.nation_id))
    else:
        player_nation = (
            db.get(Nation, player.nation_id) if getattr(player, "nation_id", None) else None
        )
    team_nation = _nation_by_country(db, getattr(team, "country", None))
    league_region = getattr(league, "region", None) if league is not None else None
    raw_prestige = getattr(league, "prestige", 5) if league is not None else 5
    try:
        league_prestige = int(raw_prestige)
    except (TypeError, ValueError):
        league_prestige = 5
    if not 1 <= league_prestige <= 10:
        league_prestige = 5

    birth_city = getattr(player, "birth_city", None)
    team_city = getattr(team, "city", None)
    team_id = int(team.id)

    prior_on_team = False
    player_id = getattr(player, "id", None)
    if player_id is not None:
        if geo_cache is not None:
            prior_on_team = team_id in geo_cache.get("prior_teams", {}).get(int(player_id), set())
        else:
            prior_on_team = (
                db.scalar(
                    select(PlayerSeasonStats.id)
                    .where(
                        PlayerSeasonStats.player_id == int(player_id),
                        PlayerSeasonStats.team_id == team_id,
                    )
                    .limit(1)
                )
                is not None
            )
    city_match = (
        _norm_text(birth_city) is not None
        and _norm_text(birth_city) == _norm_text(team_city)
    )
    is_hometown_team = bool(prior_on_team or city_match)

    player_nation_id = int(player.nation_id) if player.nation_id is not None else None
    team_nation_id = int(team_nation.id) if team_nation is not None else None
    is_hometown_nation = (
        player_nation_id is not None
        and team_nation_id is not None
        and player_nation_id == team_nation_id
    )

    player_region = getattr(player_nation, "region", None) if player_nation else None
    team_region = getattr(team_nation, "region", None) if team_nation else None
    is_home_region = bool(
        player_region
        and (
            _norm_text(player_region) == _norm_text(team_region)
            or _norm_text(player_region) == _norm_text(league_region)
        )
    )
    # Kept on the geography payload for old stored flags; Culture scoring
    # does not use the relocate check.
    location_changed = not (is_hometown_nation or is_home_region)
    club_win_pct, trophy_count = club_culture_inputs(db, team_id)

    return GeographyContext(
        player_nation_id=player_nation_id,
        player_region=str(player_region) if player_region else None,
        player_continent=(
            str(player_nation.continent) if player_nation and player_nation.continent else None
        ),
        birth_city=str(birth_city) if birth_city else None,
        team_id=team_id,
        team_nation_id=team_nation_id,
        team_city=str(team_city) if team_city else None,
        league_region=str(league_region) if league_region else None,
        league_prestige=league_prestige,
        is_hometown_team=is_hometown_team,
        is_hometown_nation=is_hometown_nation,
        is_home_region=is_home_region,
        location_changed=location_changed,
        club_win_pct=club_win_pct,
        trophy_count=trophy_count,
    )


def hard_no_vetoes(
    prefs: PlayerPreferences,
    offer: Any,
    geo: GeographyContext,
) -> list[str]:
    """Absolute veto reasons for this offer. Empty means the offer is eligible."""
    nos = prefs.hard_nos
    reasons: list[str] = []
    if geo.team_id in nos.team_ids:
        reasons.append("hard_team")
    if geo.team_nation_id is not None and geo.team_nation_id in nos.nation_ids:
        reasons.append("hard_nation")
    blocked_regions = {_norm_text(region) for region in nos.regions}
    if blocked_regions and (
        _norm_text(geo.league_region) in blocked_regions
        or (geo.is_home_region and _norm_text(geo.player_region) in blocked_regions)
    ):
        reasons.append("hard_region")
    if nos.hometown_team and geo.is_hometown_team:
        reasons.append("hard_hometown_team")
    if nos.hometown_nation and geo.is_hometown_nation:
        reasons.append("hard_hometown_nation")
    if nos.home_region and geo.is_home_region:
        reasons.append("hard_home_region")
    if nos.min_prestige is not None and geo.league_prestige < nos.min_prestige:
        reasons.append("hard_min_prestige")
    years = int(offer.years)
    aav = int(offer.aav)
    total = int(offer.total)
    if nos.min_years is not None and years < nos.min_years:
        reasons.append("hard_min_years")
    if nos.max_years is not None and years > nos.max_years:
        reasons.append("hard_max_years")
    if nos.min_aav is not None and aav < nos.min_aav:
        reasons.append("hard_min_aav")
    if nos.max_aav is not None and aav > nos.max_aav:
        reasons.append("hard_max_aav")
    if nos.min_total is not None and total < nos.min_total:
        reasons.append("hard_min_total")
    if nos.max_total is not None and total > nos.max_total:
        reasons.append("hard_max_total")
    return reasons


def soft_no_penalty(
    prefs: PlayerPreferences,
    offer: Any,
    geo: GeographyContext,
) -> tuple[float, list[str]]:
    """Fixed reason-coded soft penalties (never veto). Capped at SOFT_PENALTY_CAP."""
    nos = prefs.soft_nos
    geography_hit = False
    prestige_years_hit = False
    money_hit = False
    reasons: list[str] = []

    if geo.team_id in nos.team_ids:
        geography_hit = True
        reasons.append("soft_team")
    if geo.team_nation_id is not None and geo.team_nation_id in nos.nation_ids:
        geography_hit = True
        reasons.append("soft_nation")
    blocked_regions = {_norm_text(region) for region in nos.regions}
    if blocked_regions and (
        _norm_text(geo.league_region) in blocked_regions
        or (geo.is_home_region and _norm_text(geo.player_region) in blocked_regions)
    ):
        geography_hit = True
        reasons.append("soft_region")
    if nos.hometown_team and geo.is_hometown_team:
        geography_hit = True
        reasons.append("soft_hometown_team")
    if nos.hometown_nation and geo.is_hometown_nation:
        geography_hit = True
        reasons.append("soft_hometown_nation")
    if nos.home_region and geo.is_home_region:
        geography_hit = True
        reasons.append("soft_home_region")

    years = int(offer.years)
    aav = int(offer.aav)
    total = int(offer.total)
    if nos.min_prestige is not None and geo.league_prestige < nos.min_prestige:
        prestige_years_hit = True
        reasons.append("soft_min_prestige")
    if nos.min_years is not None and years < nos.min_years:
        prestige_years_hit = True
        reasons.append("soft_min_years")
    if nos.max_years is not None and years > nos.max_years:
        prestige_years_hit = True
        reasons.append("soft_max_years")
    if nos.min_aav is not None and aav < nos.min_aav:
        money_hit = True
        reasons.append("soft_min_aav")
    if nos.max_aav is not None and aav > nos.max_aav:
        money_hit = True
        reasons.append("soft_max_aav")
    if nos.min_total is not None and total < nos.min_total:
        money_hit = True
        reasons.append("soft_min_total")
    if nos.max_total is not None and total > nos.max_total:
        money_hit = True
        reasons.append("soft_max_total")

    penalty = 0.0
    if geography_hit:
        penalty += SOFT_PENALTY["geography"]
    if prestige_years_hit:
        penalty += SOFT_PENALTY["prestige_years"]
    if money_hit:
        penalty += SOFT_PENALTY["money"]
    return min(SOFT_PENALTY_CAP, penalty), reasons


def score_components(
    prefs: PlayerPreferences,
    offer: Any,
    geo: GeographyContext,
    *,
    overall: Any = None,
) -> dict[str, float]:
    """Per-weight-key component scores in [0, 1].

    Stars (overall 70+) only get a hometown pull for their hometown nation.
    Prior club, birth city, and home region do not count as home when the
    player is not from that nation.
    """
    soft = prefs.soft_nos
    if is_star_overall(overall) and not geo.is_hometown_nation:
        hometown = 0.0
    elif geo.is_hometown_team:
        hometown = 1.0
    elif geo.is_hometown_nation:
        hometown = 0.7
    elif geo.is_home_region:
        hometown = 0.4
    else:
        hometown = 0.0

    prestige = _clamp01(geo.league_prestige / 10.0)
    years = int(offer.years)
    aav = int(offer.aav)
    total = int(offer.total)
    years_fit = _fit_in_bounds(years, soft.min_years, soft.max_years)
    if soft.min_years is None and soft.max_years is None:
        # Prefer mid-length deals when the player expressed no year preference.
        years_fit = _clamp01(1.0 - abs(years - 3) / 5.0)

    aav_fit = _fit_in_bounds(aav, soft.min_aav, soft.max_aav)
    if soft.min_aav is None and soft.max_aav is None:
        aav_fit = _clamp01(math.log10(max(aav, 1)) / math.log10(40_000_000))

    money_fit = _fit_in_bounds(total, soft.min_total, soft.max_total)
    if soft.min_total is None and soft.max_total is None:
        money_fit = _clamp01(math.log10(max(total, 1)) / math.log10(160_000_000))

    culture = culture_score(geo.club_win_pct, geo.trophy_count)

    return {
        "hometown": hometown,
        "money": money_fit,
        "years": years_fit,
        "aav": aav_fit,
        "league_prestige": prestige,
        "culture": culture,
    }


def _preferred_bonuses(prefs: PlayerPreferences, geo: GeographyContext) -> float:
    bonus = 0.0
    if geo.team_id in prefs.preferred_team_ids:
        bonus += PREFERRED_BONUS
    if geo.team_nation_id is not None and geo.team_nation_id in prefs.preferred_nation_ids:
        bonus += PREFERRED_BONUS
    preferred_regions = {_norm_text(region) for region in prefs.preferred_regions}
    if preferred_regions and (
        _norm_text(geo.league_region) in preferred_regions
        or (geo.is_home_region and _norm_text(geo.player_region) in preferred_regions)
    ):
        bonus += PREFERRED_BONUS
    return min(PREFERRED_BONUS_CAP, bonus)


def score_offer_utility(
    prefs: PlayerPreferences,
    offer: Any,
    geo: GeographyContext,
    *,
    overall: Any = None,
    scale_star_weights: bool = True,
) -> UtilityBreakdown:
    """Score one offer. Hard nos veto (utility -inf); soft nos only penalize.

    ``overall`` is current-season overall. Stars rescale prestige and Culture
    weights for this score only; the stored preference profile is unchanged.
    Hole fill compares free agents with ``scale_star_weights=False`` so a
    star is not punished for Culture weight when two players share a club
    offer. Club-vs-club preference still uses the star scale.
    """
    veto_reasons = hard_no_vetoes(prefs, offer, geo)
    if veto_reasons:
        return UtilityBreakdown(
            vetoed=True,
            veto_reasons=tuple(veto_reasons),
            soft_penalty=0.0,
            soft_reasons=(),
            components={key: 0.0 for key in WEIGHT_KEYS},
            bonuses=0.0,
            utility=_NEG_INF,
            offer=offer,
        )

    components = score_components(prefs, offer, geo, overall=overall)
    weights = (
        scoring_weights_for_overall(prefs.weights, overall)
        if scale_star_weights
        else prefs.weights.normalized()
    )
    base = sum(float(getattr(weights, key)) * float(components[key]) for key in WEIGHT_KEYS)
    soft_penalty, soft_reasons = soft_no_penalty(prefs, offer, geo)
    bonuses = _preferred_bonuses(prefs, geo)
    utility = base + bonuses - soft_penalty
    return UtilityBreakdown(
        vetoed=False,
        veto_reasons=(),
        soft_penalty=float(soft_penalty),
        soft_reasons=tuple(soft_reasons),
        components=components,
        bonuses=float(bonuses),
        utility=float(utility),
        offer=offer,
    )