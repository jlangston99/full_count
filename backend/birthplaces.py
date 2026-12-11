"""
FILE GUIDE — city / state birthplace texture
=============================================
What this file does:
    Picks a display birthplace (city and state) from existing geography CSVs.
    The place is in the birth nation, or in the second nationality when that
    heritage flag is set. No coordinates, maps, or new GIS.

Who calls it:
    Player creation (seed, roster fill, offseason development) and a one-time
    backfill for players who predate this field.

Key concepts:
    - states.csv nation_id and cities.csv state_id are geography source ids
      (nations.csv id), not database primary keys.
    - Stored result is two strings: birth_city and birth_state.
"""

from __future__ import annotations

import csv
import math
import random
from functools import lru_cache

from backend.config import get_settings
from backend.models import Player


def format_birthplace(city: str | None, state: str | None) -> str | None:
    """Join city and state for display. Either piece alone is enough."""
    parts = [part.strip() for part in (city, state) if part and str(part).strip()]
    if not parts:
        return None
    return ", ".join(parts)


def _csv_path(name: str):
    return get_settings().data_dir / "csv" / name


def _clean_place_name(raw: str | None) -> str:
    text = (raw or "").strip()
    # Geography export uses "_" where a character was dropped (e.g. H_adam).
    return text.replace("_", "")


@lru_cache(maxsize=1)
def _cities_by_nation_source_id() -> dict[int, tuple[tuple[str, str, float], ...]]:
    """Nation geography id → (city, state, weight) rows. Weight favors larger cities mildly."""
    states: dict[int, tuple[int, str]] = {}
    states_path = _csv_path("states.csv")
    if states_path.exists():
        with states_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    state_id = int((row.get("id") or "").strip())
                    nation_source_id = int((row.get("nation_id") or "").strip())
                except ValueError:
                    continue
                name = _clean_place_name(row.get("name"))
                if name:
                    states[state_id] = (nation_source_id, name)

    grouped: dict[int, list[tuple[str, str, float]]] = {}
    cities_path = _csv_path("cities.csv")
    if cities_path.exists():
        with cities_path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                city = _clean_place_name(row.get("name"))
                if not city:
                    continue
                try:
                    state_id = int((row.get("state_id") or "").strip())
                except ValueError:
                    continue
                state = states.get(state_id)
                if state is None:
                    continue
                nation_source_id, state_name = state
                try:
                    population = int(float((row.get("pop") or "0").strip() or "0"))
                except ValueError:
                    population = 0
                weight = math.sqrt(max(population, 1))
                grouped.setdefault(nation_source_id, []).append((city, state_name, weight))

    return {key: tuple(value) for key, value in grouped.items()}


def _pick_city(nation_source_id: int | None, rng: random.Random) -> tuple[str, str] | None:
    if nation_source_id is None:
        return None
    options = _cities_by_nation_source_id().get(int(nation_source_id))
    if not options:
        return None
    weights = [row[2] for row in options]
    city, state, _weight = rng.choices(options, weights=weights, k=1)[0]
    return city, state


def choose_birthplace(
    birth_source_id: int | None,
    heritage_source_id: int | None = None,
    rng: random.Random | None = None,
) -> tuple[str, str] | None:
    """
    Pick (city, state) in the birth nation, or the second nationality when set.

    About half of heritage players are born in the second nation's cities; the
    rest (and everyone without a heritage flag) use the birth nation. If the
    chosen country has no cities on file, fall back to the other.
    """
    rng = rng or random.Random()
    birth_id = int(birth_source_id) if birth_source_id is not None else None
    heritage_id = int(heritage_source_id) if heritage_source_id is not None else None
    if heritage_id is not None and heritage_id == birth_id:
        heritage_id = None

    primary = birth_id
    alternate = heritage_id
    if heritage_id is not None and rng.random() < 0.5:
        primary, alternate = heritage_id, birth_id

    chosen = _pick_city(primary, rng)
    if chosen is None and alternate is not None and alternate != primary:
        chosen = _pick_city(alternate, rng)
    return chosen


def assign_player_birthplace(
    player: Player,
    *,
    birth_source_id: int | None,
    heritage_source_id: int | None = None,
    rng: random.Random | None = None,
) -> bool:
    """Write birth_city / birth_state on ``player``. Returns True when a place was set."""
    chosen = choose_birthplace(birth_source_id, heritage_source_id, rng=rng)
    if chosen is None:
        return False
    player.birth_city, player.birth_state = chosen
    return True


def backfill_missing_birthplaces(db) -> int:
    """Fill city/state for players who have a nation but no birthplace yet."""
    from sqlalchemy import select

    from backend.models import Nation
    from backend.names_parser import get_name_generator

    generator = get_name_generator()
    generator.ensure_loaded()
    nations = {row.id: row for row in db.scalars(select(Nation)).all()}
    updated = 0
    pending = db.scalars(select(Player).where(Player.birth_city.is_(None))).all()
    for player in pending:
        birth = nations.get(player.nation_id) if player.nation_id else None
        heritage = nations.get(player.secondary_nation_id) if getattr(player, "secondary_nation_id", None) else None
        birth_profile = generator.get_nation(birth.name) if birth is not None else None
        heritage_profile = generator.get_nation(heritage.name) if heritage is not None else None
        if birth_profile is None and heritage_profile is None:
            continue
        rng = random.Random((player.id or 0) * 17 + 3)
        if assign_player_birthplace(
            player,
            birth_source_id=birth_profile.source_id if birth_profile else None,
            heritage_source_id=heritage_profile.source_id if heritage_profile else None,
            rng=rng,
        ):
            updated += 1
    if updated:
        db.flush()
    return updated
