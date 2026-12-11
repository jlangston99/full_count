"""
FILE GUIDE — national-team switch policy
========================================
What this file does:
    One commissioner rule at a time for dual-eligible players (birth nation
    plus heritage). Modes do not stack. The appearance log is the history
    for every mode except the plain year lock, which still uses the player
    lock columns and clears on the season change.

Who calls it:
    Roster pools, the sim when a national lineup is chosen, world settings,
    and the player page lock sentence.

Modes:
    off          — both nations, any time
    season       — default. One nation per calendar season. Clears next season.
    cooldown     — after appearing for A, the other nation waits x full seasons.
                   x=1 still blocks the following season (by-year does not).
                   Playing A again does not move the anchor. Appearing for B does.
    lifetime     — first appearance locks that nation
    until_age    — under age y, no lock (same-year switch allowed). At y or
                   older, lock to the last nation; the first appearance at
                   that age locks if they have none yet.
    max_switches — a switch is consecutive NT seasons for different nations.
                   After z switches, lock to the current nation for life.
                   z=0 is the same as lifetime.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.models import NationalTeamAppearance, Player

NT_SWITCH_MODES = ("off", "season", "cooldown", "lifetime", "until_age", "max_switches")
PARAM_MODES = ("cooldown", "until_age", "max_switches")

_MODE_ALIASES = {
    "year": "season",
    "by_year": "season",
    "on": "season",
}


def _holds_nationality(player: Player, nation_id: int) -> bool:
    """Birth nation, or the heritage nation when that flag is set."""
    if player.nation_id == nation_id:
        return True
    secondary_id = getattr(player, "secondary_nation_id", None)
    return secondary_id == nation_id


def normalize_nt_switch(mode: str, param: int | None) -> tuple[str, int | None]:
    """Validate a mode and the parameter it needs. Raises ValueError."""
    key = _MODE_ALIASES.get(str(mode or "").strip().lower(), str(mode or "").strip().lower())
    if key not in NT_SWITCH_MODES:
        raise ValueError(
            "National team switch rule must be off, by year, cooldown, lifetime, until age, or max switches."
        )
    if key == "cooldown":
        value = 1 if param is None else int(param)
        if value < 1:
            raise ValueError("Cooldown must be at least 1 year.")
        return key, value
    if key == "until_age":
        value = 25 if param is None else int(param)
        if value < 1:
            raise ValueError("Age lock must be at least 1.")
        return key, value
    if key == "max_switches":
        value = 1 if param is None else int(param)
        if value < 0:
            raise ValueError("Lifetime switches cannot be negative.")
        return key, value
    return key, None


def param_for_mode(mode: str, stored: int | None) -> int | None:
    """Parameter for a stored mode. Bad stored values fall back to the default."""
    try:
        _mode, param = normalize_nt_switch(mode, stored)
    except ValueError:
        _mode, param = normalize_nt_switch(mode, None)
    return param


def policy_from_meta(meta) -> tuple[str, int | None]:
    """Resolve the switch rule. A null mode on an old save follows the boolean."""
    if meta is None:
        return "season", None
    raw_mode = getattr(meta, "nt_switch_mode", None)
    stored_param = getattr(meta, "nt_switch_param", None)
    if raw_mode:
        mode = str(raw_mode).strip().lower()
        if mode not in NT_SWITCH_MODES:
            mode = ""
    else:
        mode = ""
    if not mode:
        flag = getattr(meta, "one_nt_per_year", None)
        mode = "off" if flag is False or flag == 0 else "season"
    return mode, param_for_mode(mode, stored_param)


def get_nt_switch_policy(db: Session) -> tuple[str, int | None]:
    """World switch rule. Missing meta means by year, the default for new worlds."""
    from backend.models import WorldMeta

    return policy_from_meta(db.get(WorldMeta, 1))


def set_nt_switch_policy(
    db: Session,
    mode: str | None = None,
    param: int | None = None,
    *,
    param_set: bool = False,
) -> tuple[str, int | None]:
    """Persist one mode. The year-lock boolean stays in step for old API readers."""
    from backend.models import WorldMeta

    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    current_mode, _current_param = policy_from_meta(meta)
    next_mode = current_mode if mode is None else mode
    if param_set:
        next_param = param
    elif next_mode in PARAM_MODES:
        next_param = getattr(meta, "nt_switch_param", None)
    else:
        next_param = None
    stored_mode, stored_param = normalize_nt_switch(next_mode, next_param)
    meta.nt_switch_mode = stored_mode
    if stored_mode in PARAM_MODES:
        meta.nt_switch_param = stored_param
    meta.one_nt_per_year = stored_mode == "season"
    db.flush()
    return stored_mode, stored_param


def ordered_appearances(appearances: list[tuple] | None) -> list[tuple[int, int, int]]:
    """(nation_id, season, row_id) sorted by season, then row id."""
    ordered: list[tuple[int, int, int]] = []
    for index, row in enumerate(appearances or []):
        nation_id = int(row[0])
        season = int(row[1])
        row_id = int(row[2]) if len(row) > 2 else index
        ordered.append((nation_id, season, row_id))
    ordered.sort(key=lambda item: (item[1], item[2]))
    return ordered


def effective_appearances(player: Player, appearances: list[tuple] | None) -> list[tuple[int, int, int]]:
    """Log rows, plus the year-lock columns when that season is not already logged."""
    ordered = ordered_appearances(appearances)
    locked_id = getattr(player, "nt_locked_nation_id", None)
    lock_season = getattr(player, "nt_lock_season", None)
    if locked_id is None or lock_season is None:
        return ordered
    key = (int(locked_id), int(lock_season))
    if any((nation_id, season) == key for nation_id, season, _row_id in ordered):
        return ordered
    ordered.append((key[0], key[1], -1))
    ordered.sort(key=lambda item: (item[1], item[2]))
    return ordered


def _streak_anchor(appearances: list[tuple[int, int, int]]) -> tuple[int, int] | None:
    """Season the current nation streak started, and that nation. None if no cups."""
    if not appearances:
        return None
    nation_id = appearances[-1][0]
    anchor = appearances[-1][1]
    for nation, season, _row_id in reversed(appearances):
        if nation != nation_id:
            break
        anchor = season
    return anchor, nation_id


def switch_count(appearances: list[tuple] | None) -> tuple[int, int | None]:
    """Switches across consecutive NT seasons, and the nation of the latest appearance.

    The nation for a season is the first appearance that season. A second nation
    in the same season is not a switch.
    """
    ordered = ordered_appearances(appearances)
    season_nation: dict[int, int] = {}
    for nation_id, season, _row_id in ordered:
        season_nation.setdefault(season, nation_id)
    if not season_nation:
        return 0, None
    nations = [season_nation[season] for season in sorted(season_nation)]
    switches = sum(1 for index in range(1, len(nations)) if nations[index] != nations[index - 1])
    return switches, nations[-1]


def _year_lock_in_force(player: Player, season: int | None) -> bool:
    locked_id = getattr(player, "nt_locked_nation_id", None)
    if locked_id is None:
        return False
    lock_season = getattr(player, "nt_lock_season", None)
    if season is not None and lock_season is not None and int(lock_season) != int(season):
        return False
    return True


def player_eligible_for_nation(
    player: Player,
    nation_id: int,
    *,
    season: int | None = None,
    lock_enabled: bool = True,
    mode: str | None = None,
    param: int | None = None,
    appearances: list[tuple] | None = None,
) -> bool:
    """True when this player may be chosen for nation_id under the switch rule."""
    if not player.is_active:
        return False
    if not _holds_nationality(player, nation_id):
        return False
    resolved = mode if mode is not None else ("season" if lock_enabled else "off")
    if resolved not in NT_SWITCH_MODES:
        resolved = "season" if lock_enabled else "off"
    if resolved == "off":
        return True
    if resolved == "season":
        if not _year_lock_in_force(player, season):
            return True
        return getattr(player, "nt_locked_nation_id", None) == nation_id

    used_param = param_for_mode(resolved, param)
    history = effective_appearances(player, appearances)
    if resolved == "cooldown":
        anchor = _streak_anchor(history)
        if anchor is None:
            return True
        anchor_season, current_nation = anchor
        if nation_id == current_nation:
            return True
        # x full seasons after the anchor season. x=1 opens at anchor+2, not the next year.
        if season is None:
            return False
        return int(season) >= int(anchor_season) + int(used_param or 1) + 1
    if resolved == "lifetime":
        if not history:
            return True
        return history[0][0] == nation_id
    if resolved == "until_age":
        age_limit = int(used_param or 25)
        if int(getattr(player, "age", 0) or 0) < age_limit:
            return True
        if not history:
            return True
        return history[-1][0] == nation_id
    if resolved == "max_switches":
        limit = int(used_param if used_param is not None else 1)
        if limit <= 0:
            if not history:
                return True
            return history[0][0] == nation_id
        used, latest = switch_count(history)
        if used >= limit and latest is not None:
            return latest == nation_id
        return True
    return True


def describe_nt_lock(
    player: Player,
    *,
    mode: str,
    param: int | None,
    season: int | None,
    appearances: list[tuple] | None,
    nation_labels: dict[int, str],
) -> str | None:
    """Plain-language lock for the player page. None when there is nothing to say."""
    if mode == "off":
        return None

    def label_for(nation_id: int | None) -> str:
        if nation_id is None:
            return "NT"
        return nation_labels.get(int(nation_id)) or "NT"

    if mode == "season":
        if not _year_lock_in_force(player, season):
            return None
        locked_id = getattr(player, "nt_locked_nation_id", None)
        lock_season = getattr(player, "nt_lock_season", None)
        if locked_id is None or lock_season is None:
            return f"{label_for(locked_id)} this season"
        return f"{label_for(locked_id)} until {int(lock_season) + 1}"

    history = effective_appearances(player, appearances)
    if mode == "cooldown":
        anchor = _streak_anchor(history)
        if anchor is None:
            return None
        anchor_season, current_nation = anchor
        years = int(param_for_mode(mode, param) or 1)
        opens = int(anchor_season) + years + 1
        if season is not None and int(season) >= opens:
            return None
        return f"{label_for(current_nation)} until {opens}"
    if mode == "lifetime":
        if not history:
            return None
        return "lifetime lock"
    if mode == "until_age":
        age_limit = int(param_for_mode(mode, param) or 25)
        if int(getattr(player, "age", 0) or 0) < age_limit:
            return f"Free to switch until age {age_limit}"
        if not history:
            return f"First national team at age {age_limit} locks for life"
        return f"Locked to {label_for(history[-1][0])} from age {age_limit}"
    if mode == "max_switches":
        limit = int(param_for_mode(mode, param) if param_for_mode(mode, param) is not None else 1)
        if limit <= 0:
            return "lifetime lock" if history else None
        used, _latest = switch_count(history)
        return f"{used} of {limit} switches used"
    return None


def load_nt_appearances(db: Session, player_ids: list[int]) -> dict[int, list[tuple[int, int, int]]]:
    """Appearance log grouped by player: (nation_id, season, row id)."""
    ids = [int(player_id) for player_id in player_ids if player_id is not None]
    grouped: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    if not ids:
        return grouped
    rows = db.scalars(
        select(NationalTeamAppearance).where(NationalTeamAppearance.player_id.in_(ids))
    ).all()
    for row in rows:
        grouped[int(row.player_id)].append((int(row.nation_id), int(row.season), int(row.id)))
    return grouped


def nt_appearance_is_new(db: Session, player_id: int, nation_id: int, season: int | None) -> bool:
    """True when this player has no logged cup for this nation and season yet."""
    if season is None:
        return False
    existing = db.scalar(
        select(NationalTeamAppearance.id).where(
            NationalTeamAppearance.player_id == int(player_id),
            NationalTeamAppearance.nation_id == int(nation_id),
            NationalTeamAppearance.season == int(season),
        )
    )
    return existing is None


def record_nt_lineup_appearance(
    db: Session,
    player: Player,
    nation_id: int,
    season: int | None,
) -> bool:
    """Log a national-team lineup. In by-year mode, also set the season lock.

    Returns True when a new log row or a new year lock was written. Refuses a
    nation the current rule does not allow. Idempotent for the same cup and season.
    """
    if season is None or player.id is None:
        return False
    mode, param = get_nt_switch_policy(db)
    history = load_nt_appearances(db, [player.id]).get(player.id, [])
    if not player_eligible_for_nation(
        player,
        nation_id,
        season=season,
        mode=mode,
        param=param,
        appearances=history,
    ):
        return False
    created = False
    if nt_appearance_is_new(db, player.id, nation_id, season):
        db.add(
            NationalTeamAppearance(
                player_id=int(player.id),
                nation_id=int(nation_id),
                season=int(season),
            )
        )
        db.flush()
        created = True
    locked_now = False
    if mode == "season":
        from backend.roster_utils import lock_player_to_national_team

        locked_now = lock_player_to_national_team(
            player, nation_id, season=int(season), lock_enabled=True
        )
        # The appearance flush above runs before this column write. Session
        # autoflush is off, so the year lock has to be flushed on its own.
        if locked_now:
            db.flush()
    return created or locked_now


def national_pool_players(db: Session, nation_id: int, season: int | None) -> list[Player]:
    """Active players who may play for this nation under the world switch rule."""
    mode, param = get_nt_switch_policy(db)
    heritage = or_(Player.nation_id == nation_id, Player.secondary_nation_id == nation_id)
    active = Player.is_active.is_(True)
    if mode in ("off", "season"):
        from backend.roster_utils import national_eligibility_clause

        return list(
            db.scalars(
                select(Player).where(
                    national_eligibility_clause(
                        nation_id,
                        season=season,
                        lock_enabled=mode == "season",
                    )
                )
            ).all()
        )
    candidates = list(db.scalars(select(Player).where(and_(active, heritage))).all())
    if not candidates:
        return []
    grouped = load_nt_appearances(db, [player.id for player in candidates])
    return [
        player
        for player in candidates
        if player_eligible_for_nation(
            player,
            nation_id,
            season=season,
            mode=mode,
            param=param,
            appearances=grouped.get(player.id, []),
        )
    ]
