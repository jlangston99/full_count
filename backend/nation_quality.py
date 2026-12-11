"""
FILE GUIDE — Nation baseball quality tiers
==========================================
Maps Nation.baseball_quality (0–6) to max potential and tier labels.

Effective quality (tier labels / legacy) blends and rounds to 0–6:
  - 60% stored baseball_quality
  - 10% population factor
  - 10% total GDP factor (population × GDP/capita)
  - 10% GDP per capita factor (ratio)
  - 10% proximity factor (max of own BQ and best external BQ from
    land-touch proxy or same club league)

Player max_pot (SIM-286) uses a continuous blend (no 0–6 buckets). When stored
BQ is 0 (random start), socio factors are stretched into a band whose ceiling is
the continuous blend at stored BQ=1 with the same socio — so BQ=0 never outranks
a BQ=1 peer. Stored BQ ≥ 1 keeps the live 60/10/10/10/10 weights.

Stored quality starts at 0 and climbs via offseason auto-adjust (SIM-19) unless
the editor unchecks "Let AI update BQ" (sticky manual). Effective quality is computed.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Callable, Iterable, Mapping, Protocol, Sequence

QUALITY_MIN = 0
QUALITY_MAX = 6

# Player-creation blend weights (sum to 1.0).
STORED_WEIGHT = 0.60
POP_WEIGHT = 0.10
TOTAL_GDP_WEIGHT = 0.10
GDP_PC_WEIGHT = 0.10
PROXIMITY_WEIGHT = 0.10

# Backward-compatible alias (removed 89/11 split).
POPULATION_WEIGHT = POP_WEIGHT

TIER_NAMES: dict[int, str] = {
    0: "Non-Existent",
    1: "Poor",
    2: "Bad",
    3: "Average",
    4: "Good",
    5: "Great",
    6: "Elite",
}


class NationQualityLike(Protocol):
    baseball_quality: int
    population: int


def clamp_quality(quality: int | None) -> int:
    """Clamp a quality value into the valid 0–6 range."""
    if quality is None:
        return QUALITY_MIN
    return max(QUALITY_MIN, min(QUALITY_MAX, int(quality)))


def max_pot_for_quality(quality: int | None) -> int:
    """Return max potential (20–80) for a nation quality tier."""
    return 20 + 10 * clamp_quality(quality)


def tier_name_for_quality(quality: int | None) -> str:
    """Human-readable tier name for a quality value."""
    return TIER_NAMES[clamp_quality(quality)]


def population_quality_factor(population: int | None) -> float:
    """
    Map population onto a continuous 0–6 scale (log10).

    Rough guide: ~100k → 0, ~10M → 3, ~1B+ → 6.
    """
    pop = max(1, int(population or 0))
    # log10(1e5)=5 → 0; log10(1e9)=9 → 6
    return max(0.0, min(float(QUALITY_MAX), (math.log10(pop) - 5.0) / 4.0 * float(QUALITY_MAX)))


def gdp_quality_factor(gdp_per_capita: int | None) -> float:
    """
    Map GDP per capita (USD) onto a continuous 0–6 scale (log10).

    Rough guide: ~$500 → 0, ~$7k → 3, ~$100k+ → 6.
    """
    gdp_pc = max(1, int(gdp_per_capita or 0))
    # log10(500)≈2.7 → 0; log10(1e5)=5 → 6
    return max(0.0, min(float(QUALITY_MAX), (math.log10(gdp_pc) - 2.7) / 2.3 * float(QUALITY_MAX)))


def total_gdp_quality_factor(
    population: int | None,
    gdp_per_capita: int | None = None,
) -> float:
    """
    Map total GDP (population × GDP/capita) onto a continuous 0–6 scale (log10).

    Rough guide: ~$100M → 0, ~$100B → 3, ~$10T+ → 6.
    """
    pop = max(1, int(population or 0))
    gdp_pc = max(1, int(gdp_per_capita or 0))
    total_gdp = pop * gdp_pc
    # log10(1e8)=8 → 0; log10(1e14)=14 → 6
    return max(0.0, min(float(QUALITY_MAX), (math.log10(total_gdp) - 8.0) / 6.0 * float(QUALITY_MAX)))


def socioeconomic_quality_factor(
    population: int | None,
    gdp_per_capita: int | None = None,
) -> float:
    """Legacy helper: average of population and GDP/capita factors."""
    pop_factor = population_quality_factor(population)
    if gdp_per_capita is None or int(gdp_per_capita or 0) <= 0:
        return pop_factor
    gdp_factor = gdp_quality_factor(gdp_per_capita)
    return 0.5 * pop_factor + 0.5 * gdp_factor


def proximity_quality_factor(
    stored_quality: int | None,
    external_qualities: Iterable[int] | None = None,
) -> float:
    """
    Proximity term on 0–6 scale: max(own stored BQ, best external BQ).

    Isolated nations with no better neighbor keep their own BQ (no island penalty).
    """
    own = float(clamp_quality(stored_quality))
    best = own
    for raw in external_qualities or ():
        q = float(clamp_quality(raw))
        if q > best:
            best = q
    return best


def _merge_external_qualities(
    proximity_qualities: Iterable[int] | None,
    neighbor_stored_qualities: Iterable[int] | None,
    club_league_qualities: Iterable[int] | None,
) -> list[int]:
    merged: list[int] = []
    for group in (proximity_qualities, neighbor_stored_qualities, club_league_qualities):
        if group:
            merged.extend(int(clamp_quality(q)) for q in group)
    return merged


def _effective_quality_blend(
    *,
    stored_quality: int | None,
    population: int | None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> float:
    stored = clamp_quality(stored_quality)
    external = _merge_external_qualities(
        proximity_qualities,
        neighbor_stored_qualities,
        club_league_qualities,
    )
    return (
        STORED_WEIGHT * float(stored)
        + POP_WEIGHT * population_quality_factor(population)
        + TOTAL_GDP_WEIGHT * total_gdp_quality_factor(population, gdp_per_capita)
        + GDP_PC_WEIGHT * gdp_quality_factor(gdp_per_capita)
        + PROXIMITY_WEIGHT * proximity_quality_factor(stored, external)
    )


def _socio_factor_average(
    *,
    stored_quality: int | None,
    population: int | None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> float:
    """Mean of pop / total-GDP / GDP-pc / proximity factors on the 0–6 scale."""
    stored = clamp_quality(stored_quality)
    external = _merge_external_qualities(
        proximity_qualities,
        neighbor_stored_qualities,
        club_league_qualities,
    )
    return 0.25 * (
        population_quality_factor(population)
        + total_gdp_quality_factor(population, gdp_per_capita)
        + gdp_quality_factor(gdp_per_capita)
        + proximity_quality_factor(stored, external)
    )


def _stretched_bq0_blend(
    *,
    population: int | None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> float:
    """
    SIM-286: stretch socio ranking at stored BQ=0 into a real talent band.

    Ceiling is the continuous 60/10/10/10/10 blend at stored BQ=1 with the same
    socio inputs, so random-start nations never outrank a BQ=1 peer.

    Micro-states (pop < 1M) get an extra population ceiling so high GDP/capita
    islands cannot match large-nation stretch pots (plan option C).
    """
    socio_avg = _socio_factor_average(
        stored_quality=0,
        population=population,
        gdp_per_capita=gdp_per_capita,
        proximity_qualities=proximity_qualities,
        neighbor_stored_qualities=neighbor_stored_qualities,
        club_league_qualities=club_league_qualities,
    )
    blend_at_bq1 = _effective_quality_blend(
        stored_quality=1,
        population=population,
        gdp_per_capita=gdp_per_capita,
        proximity_qualities=proximity_qualities,
        neighbor_stored_qualities=neighbor_stored_qualities,
        club_league_qualities=club_league_qualities,
    )
    stretched = min(socio_avg, blend_at_bq1)
    micro_ceiling = _bq0_micro_population_ceiling(population)
    if micro_ceiling is not None:
        stretched = min(stretched, micro_ceiling)
    return stretched


# Pop below this at BQ=0 gets an extra blend ceiling (SIM-286 C).
_BQ0_MICRO_POP_THRESHOLD = 1_000_000


def _bq0_micro_population_ceiling(population: int | None) -> float | None:
    """
    Extra continuous-blend ceiling for micro-states at random start.

    Maps log10(pop) from ~100 → blend 0.05 (pot ~21) up to just under 1M →
    blend 0.6 (pot ~26), so Niue/Samoa stay upset threats without QF defaults.
    """
    pop = max(1, int(population or 0))
    if pop >= _BQ0_MICRO_POP_THRESHOLD:
        return None
    logp = math.log10(pop)
    t = max(0.0, min(1.0, (logp - 2.0) / 4.0))
    return 0.05 + 0.55 * t


def continuous_blend_for_nation(
    *,
    stored_quality: int | None,
    population: int | None = None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> float:
    """
    Continuous talent blend used for max_pot (and nationality weights).

    Stored BQ ≥ 1: live SIM-266 60/10/10/10/10 blend.
    Stored BQ = 0: stretched socio band capped at the BQ=1 peer blend.
    """
    stored = clamp_quality(stored_quality)
    if stored == 0:
        return _stretched_bq0_blend(
            population=population,
            gdp_per_capita=gdp_per_capita,
            proximity_qualities=proximity_qualities,
            neighbor_stored_qualities=neighbor_stored_qualities,
            club_league_qualities=club_league_qualities,
        )
    return _effective_quality_blend(
        stored_quality=stored,
        population=population,
        gdp_per_capita=gdp_per_capita,
        proximity_qualities=proximity_qualities,
        neighbor_stored_qualities=neighbor_stored_qualities,
        club_league_qualities=club_league_qualities,
    )


def continuous_max_pot_from_blend(blend: float) -> int:
    """Map a continuous quality blend to max_pot without discrete 0–6 buckets."""
    return int(round(max(20.0, min(80.0, 20.0 + 10.0 * float(blend)))))


def effective_quality(
    *,
    stored_quality: int | None,
    population: int | None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> int:
    """
    Compute talent-relevant quality from stored tier, economics, and proximity.

    Formula:
      effective = 0.60 * stored
                + 0.10 * population_factor
                + 0.10 * total_gdp_factor
                + 0.10 * gdp_per_capita_factor
                + 0.10 * proximity_factor
      result = round(effective) clamped to 0–6

    Proximity uses max(own BQ, best external BQ) where external = land-touch proxy
    (same continent or league region) ∪ same club league.

    Note: player creation uses ``max_pot_for_nation`` (continuous / stretched),
    not this rounded tier.
    """
    return clamp_quality(int(round(_effective_quality_blend(
        stored_quality=stored_quality,
        population=population,
        gdp_per_capita=gdp_per_capita,
        proximity_qualities=proximity_qualities,
        neighbor_stored_qualities=neighbor_stored_qualities,
        club_league_qualities=club_league_qualities,
    ))))


def max_pot_for_nation(
    *,
    stored_quality: int | None,
    population: int | None = None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
) -> int:
    """
    Max pot for player creation (continuous blend; BQ=0 stretch ≤ BQ=1 peer).

    Prefer this over ``max_pot_for_quality(effective_quality(...))``.
    """
    blend = continuous_blend_for_nation(
        stored_quality=stored_quality,
        population=population,
        gdp_per_capita=gdp_per_capita,
        proximity_qualities=proximity_qualities,
        neighbor_stored_qualities=neighbor_stored_qualities,
        club_league_qualities=club_league_qualities,
    )
    return continuous_max_pot_from_blend(blend)


def nationality_weights(
    qualities: Sequence[int],
    populations: Sequence[int],
    gdp_per_capitas: Sequence[int] | None = None,
    proximity_qualities: Sequence[Iterable[int] | None] | None = None,
) -> list[float]:
    """
    Selection weights from the same 60/10/10/10/10 effective-quality blend.

    When proximity lists are omitted, other nations in the candidate pool act as
    touch neighbors (same league region pool).
    """
    if not qualities:
        return []
    n = len(qualities)
    if len(populations) != n:
        raise ValueError("qualities and populations must be the same length")
    gdps = list(gdp_per_capitas) if gdp_per_capitas is not None else [0] * n
    if len(gdps) != n:
        raise ValueError("gdp_per_capitas must match qualities length")
    if proximity_qualities is not None and len(proximity_qualities) != n:
        raise ValueError("proximity_qualities must match qualities length")

    weights: list[float] = []
    for index, (quality, population, gdp_pc) in enumerate(zip(qualities, populations, gdps)):
        if proximity_qualities is not None:
            external = proximity_qualities[index]
        elif n > 1:
            external = [q for j, q in enumerate(qualities) if j != index]
        else:
            external = []
        blend = continuous_blend_for_nation(
            stored_quality=quality,
            population=population,
            gdp_per_capita=gdp_pc,
            proximity_qualities=external,
        )
        weights.append(max(0.1, blend + 1.0))
    return weights


def _nation_row_fields(
    nation: Mapping[str, object] | NationQualityLike,
    *,
    region_key: str,
    continent_key: str,
) -> tuple[object | None, int, str, str]:
    if isinstance(nation, Mapping):
        nation_id = nation.get("id")
        quality = clamp_quality(nation.get("baseball_quality"))  # type: ignore[arg-type]
        region = str(nation.get(region_key) or nation.get("region") or "WORLD")
        continent = str(nation.get(continent_key) or "")
    else:
        nation_id = getattr(nation, "id", None)
        quality = clamp_quality(getattr(nation, "baseball_quality", 0))
        region = str(getattr(nation, region_key, None) or getattr(nation, "region", None) or "WORLD")
        continent = str(getattr(nation, continent_key, None) or "")
    return nation_id, quality, region, continent


def touch_qualities_by_nation(
    nations: Iterable[Mapping[str, object] | NationQualityLike],
    *,
    region_key: str = "league_region",
    continent_key: str = "continent",
) -> dict[object, list[int]]:
    """
    Build nation_id → stored BQ of nations that 'touch' via same continent or league region.

    B2 stand-in for land adjacency until a border file ships.
    """
    members: list[tuple[object, int, str, str]] = []
    for nation in nations:
        nation_id, quality, region, continent = _nation_row_fields(
            nation,
            region_key=region_key,
            continent_key=continent_key,
        )
        if nation_id is None:
            continue
        members.append((nation_id, quality, region, continent))

    result: dict[object, list[int]] = {}
    for nation_id, _quality, region, continent in members:
        others: list[int] = []
        for other_id, other_quality, other_region, other_continent in members:
            if other_id == nation_id:
                continue
            if region == other_region or (continent and continent == other_continent):
                others.append(other_quality)
        result[nation_id] = others
    return result


def club_league_qualities_by_nation(
    nations: Iterable[Mapping[str, object] | NationQualityLike],
    teams: Iterable[Mapping[str, object]],
    *,
    country_key: str = "country",
    league_key: str = "league_id",
) -> dict[object, list[int]]:
    """
    Build nation_id → stored BQ of nations with a club in the same league.

    Uses club ``Team.country`` (not national teams) mapped to ``Nation.name``.
    """
    by_country: dict[str, tuple[object, int]] = {}
    for nation in nations:
        if isinstance(nation, Mapping):
            nation_id = nation.get("id")
            name = str(nation.get("name") or "")
            quality = clamp_quality(nation.get("baseball_quality"))  # type: ignore[arg-type]
        else:
            nation_id = getattr(nation, "id", None)
            name = str(getattr(nation, "name", "") or "")
            quality = clamp_quality(getattr(nation, "baseball_quality", 0))
        if nation_id is None or not name:
            continue
        by_country[name.casefold()] = (nation_id, quality)

    league_members: dict[object, list[tuple[object, int]]] = defaultdict(list)
    for team in teams:
        if isinstance(team, Mapping):
            league_id = team.get(league_key)
            country = str(team.get(country_key) or "")
        else:
            league_id = getattr(team, league_key, None)
            country = str(getattr(team, country_key, "") or "")
        if league_id is None or not country:
            continue
        nation_info = by_country.get(country.casefold())
        if nation_info is None:
            continue
        nation_id, quality = nation_info
        league_members[league_id].append((nation_id, quality))

    result: dict[object, list[int]] = defaultdict(list)
    for members in league_members.values():
        unique_members = list(dict.fromkeys(members))
        for nation_id, _quality in unique_members:
            for other_id, other_quality in unique_members:
                if other_id != nation_id:
                    result[nation_id].append(other_quality)
    return dict(result)


def proximity_qualities_by_nation(
    nations: Iterable[Mapping[str, object] | NationQualityLike],
    teams: Iterable[Mapping[str, object]] | None = None,
    *,
    region_key: str = "league_region",
    continent_key: str = "continent",
) -> dict[object, list[int]]:
    """Combine touch (continent/region) and club-league external BQs per nation."""
    touch = touch_qualities_by_nation(
        nations,
        region_key=region_key,
        continent_key=continent_key,
    )
    club = club_league_qualities_by_nation(nations, teams or ())
    all_ids = set(touch.keys()) | set(club.keys())
    merged: dict[object, list[int]] = {}
    for nation_id in all_ids:
        merged[nation_id] = list(touch.get(nation_id, [])) + list(club.get(nation_id, []))
    return merged


def nation_rows_for_proximity(
    nations: Iterable[object],
    *,
    league_region_for_name: Callable[[str], str | None] | None = None,
    region_key: str = "league_region",
) -> list[dict[str, object]]:
    """Build nation dict rows for proximity lookup from ORM Nation objects."""
    rows: list[dict[str, object]] = []
    for nation in nations:
        name = str(getattr(nation, "name", "") or "")
        region = getattr(nation, "region", None) or "WORLD"
        if league_region_for_name is not None and name:
            mapped = league_region_for_name(name)
            if mapped:
                region = mapped
        rows.append(
            {
                "id": getattr(nation, "id", None),
                "name": name,
                "baseball_quality": getattr(nation, "baseball_quality", 0),
                region_key: region,
                "continent": getattr(nation, "continent", None) or "",
            }
        )
    return rows


def club_team_rows_for_proximity(teams: Iterable[object]) -> list[dict[str, object]]:
    """Build team dict rows for club-league proximity from ORM Team objects."""
    rows: list[dict[str, object]] = []
    for team in teams:
        league_id = getattr(team, "league_id", None)
        if league_id is None:
            continue
        rows.append(
            {
                "country": getattr(team, "country", "") or "",
                "league_id": league_id,
            }
        )
    return rows


def neighbor_qualities_by_region(
    nations: Iterable[Mapping[str, object] | NationQualityLike],
    *,
    region_key: str = "league_region",
    continent_key: str = "continent",
    teams: Iterable[Mapping[str, object]] | None = None,
) -> dict[object, list[int]]:
    """
    Build nation_id → external stored qualities for proximity.

    When ``teams`` is provided, includes same-club-league nations; otherwise only
    touch neighbors (same continent or league region).
    """
    if teams:
        return proximity_qualities_by_nation(
            nations,
            teams,
            region_key=region_key,
            continent_key=continent_key,
        )
    return touch_qualities_by_nation(
        nations,
        region_key=region_key,
        continent_key=continent_key,
    )


def quality_payload(
    quality: int | None,
    *,
    population: int | None = None,
    gdp_per_capita: int | None = None,
    proximity_qualities: Iterable[int] | None = None,
    neighbor_stored_qualities: Iterable[int] | None = None,
    club_league_qualities: Iterable[int] | None = None,
    include_effective: bool = False,
) -> dict:
    """Serialize quality with derived max pot and tier label."""
    q = clamp_quality(quality)
    payload = {
        "baseball_quality": q,
        "quality_tier": tier_name_for_quality(q),
        "max_pot": max_pot_for_quality(q),
    }
    if gdp_per_capita is not None:
        payload["gdp_per_capita"] = int(gdp_per_capita or 0)
    if include_effective:
        eff = effective_quality(
            stored_quality=q,
            population=population,
            gdp_per_capita=gdp_per_capita,
            proximity_qualities=proximity_qualities,
            neighbor_stored_qualities=neighbor_stored_qualities,
            club_league_qualities=club_league_qualities,
        )
        payload["effective_quality"] = eff
        payload["effective_tier"] = tier_name_for_quality(eff)
        payload["effective_max_pot"] = max_pot_for_nation(
            stored_quality=q,
            population=population,
            gdp_per_capita=gdp_per_capita,
            proximity_qualities=proximity_qualities,
            neighbor_stored_qualities=neighbor_stored_qualities,
            club_league_qualities=club_league_qualities,
        )
    return payload
