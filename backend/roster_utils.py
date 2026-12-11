"""
FILE GUIDE — roster membership helpers
======================================
What this file does:
    Figures out which players belong to a team for display and simulation.
    Club teams use roster assignments; national teams pool all active players
    eligible for that nationality (dual citizens until first NT call-up lock).

Who calls it:
    `roster_fill.py`, the simulation engine, and API endpoints that list lineups.

Key concepts:
    - Nation resolution: maps team.country to a Nation row (with name aliases).
    - Dual nationality: birth nation_id is always eligible; secondary_nation_id
      (heritage flag) adds a second nation.
    - National-team switching (SIM-303): one mode at a time — off, by year
      (default), cooldown, lifetime, until age, or a lifetime switch cap.
      By year still uses nt_locked_nation_id / nt_lock_season and clears next
      season. The other modes read the appearance log. Heritage stays visible.
"""

from __future__ import annotations

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.models import Nation, Player, Team
from backend.region_data import NATION_NAME_ALIASES


def resolve_nation_for_team(db: Session, team: Team) -> Nation | None:
    """Find the Nation database row that matches this team's country or name."""
    for candidate in (team.country, team.name):
        if not candidate:
            continue
        canonical = NATION_NAME_ALIASES.get(candidate.strip(), candidate.strip())
        nation = db.scalar(select(Nation).where(Nation.name == canonical))
        if nation is not None:
            return nation
    return db.scalar(select(Nation).where(or_(Nation.name == team.name, Nation.name == team.country)))


def player_holds_nationality(player: Player, nation_id: int) -> bool:
    """True if nation_id is this player's birth nation or heritage (second) nation."""
    if player.nation_id == nation_id:
        return True
    secondary_id = getattr(player, "secondary_nation_id", None)
    return secondary_id == nation_id


def heritage_nation_ids(player: Player) -> list[int]:
    """Birth nation always; second nation only when the heritage flag is set."""
    ids: list[int] = []
    if player.nation_id is not None:
        ids.append(int(player.nation_id))
    secondary_id = getattr(player, "secondary_nation_id", None)
    if secondary_id is not None and int(secondary_id) not in ids:
        ids.append(int(secondary_id))
    return ids


def _year_lock_in_force(player: Player, season: int | None) -> bool:
    """True when a one-NT lock still applies to ``season`` (None season = still in force)."""
    locked_id = getattr(player, "nt_locked_nation_id", None)
    if locked_id is None:
        return False
    lock_season = getattr(player, "nt_lock_season", None)
    if season is not None and lock_season is not None and int(lock_season) != int(season):
        return False
    return True


def one_nt_per_year_enabled(db: Session) -> bool:
    """True only for the by-year mode. Old readers treat every other mode as off."""
    from backend.nt_switch import get_nt_switch_policy

    mode, _param = get_nt_switch_policy(db)
    return mode == "season"


def set_one_nt_per_year(db: Session, enabled: bool) -> None:
    """Map the old boolean onto by-year (on) or off. Other modes use set_nt_switch_policy."""
    from backend.nt_switch import set_nt_switch_policy

    set_nt_switch_policy(db, "season" if enabled else "off")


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
    """
    National-team eligibility for one nation.

    Birth nation is always a candidate. The second nation is a candidate when
    secondary_nation_id (heritage) is set. The world switch mode decides whether
    the other cup is open. By year (lock_enabled, the default) blocks only the
    current season. Lock off ignores the window.
    """
    from backend.nt_switch import player_eligible_for_nation as eligible

    return eligible(
        player,
        nation_id,
        season=season,
        lock_enabled=lock_enabled,
        mode=mode,
        param=param,
        appearances=appearances,
    )


def national_eligibility_clause(
    nation_id: int,
    *,
    season: int | None = None,
    lock_enabled: bool = True,
):
    """SQLAlchemy WHERE fragment for national-team pool queries."""
    heritage = or_(Player.nation_id == nation_id, Player.secondary_nation_id == nation_id)
    active = Player.is_active.is_(True)
    if not lock_enabled or not hasattr(Player, "nt_locked_nation_id"):
        return and_(active, heritage)

    open_window = or_(
        Player.nt_locked_nation_id.is_(None),
        Player.nt_locked_nation_id == nation_id,
    )
    if season is not None and hasattr(Player, "nt_lock_season"):
        # A lock recorded for a different season has expired.
        open_window = or_(
            open_window,
            and_(Player.nt_lock_season.is_not(None), Player.nt_lock_season != int(season)),
        )
    return and_(active, heritage, open_window)


def record_nt_lineup_appearance(db: Session, player: Player, nation_id: int, season: int | None) -> bool:
    """Log this national-team lineup and apply the by-year lock when that mode is on."""
    from backend.nt_switch import record_nt_lineup_appearance as record

    return record(db, player, nation_id, season)


def nt_appearance_is_new(db: Session, player_id: int, nation_id: int, season: int | None) -> bool:
    """True when the appearance log has no row yet for this player, nation, and season."""
    from backend.nt_switch import nt_appearance_is_new as is_new

    return is_new(db, player_id, nation_id, season)


def nt_callup_would_lock(player: Player, nation_id: int, *, season: int | None = None) -> bool:
    """True if selecting this player for nation_id would open a new year lock."""
    if not player_holds_nationality(player, nation_id):
        return False
    return not _year_lock_in_force(player, season)


def lock_player_to_national_team(
    player: Player,
    nation_id: int,
    *,
    season: int | None = None,
    lock_enabled: bool = True,
) -> bool:
    """
    Commit the player to one national team for ``season`` when the lock is on.

    Returns True if this call set the lock. Refuses a second nation in the same
    window. A lock from a different season can be replaced. Lock off is a no-op.
    """
    if not lock_enabled:
        return False
    if not nt_callup_would_lock(player, nation_id, season=season):
        return False
    player.nt_locked_nation_id = nation_id
    if season is not None:
        player.nt_lock_season = int(season)
    return True


def release_nt_year_locks(db: Session, season: int) -> int:
    """Clear by-year locks from before ``season``. Other switch modes keep their log."""
    from sqlalchemy import update

    from backend.nt_switch import get_nt_switch_policy

    mode, _param = get_nt_switch_policy(db)
    if mode != "season":
        return 0
    result = db.execute(
        update(Player)
        .where(Player.nt_locked_nation_id.is_not(None))
        .where(or_(Player.nt_lock_season.is_(None), Player.nt_lock_season < int(season)))
        .values(nt_locked_nation_id=None, nt_lock_season=None)
    )
    return int(result.rowcount or 0)


def lock_players_to_national_team(players: list[Player], nation_id: int) -> int:
    """Lock each unlocked player in ``players`` to nation_id. Returns how many newly locked."""
    return sum(1 for player in players if lock_player_to_national_team(player, nation_id))


def active_players_for_team(db: Session, team: Team) -> list[Player]:
    """Return players eligible to appear for this team right now."""
    # Plain: national teams draw from eligible citizens (respecting the year lock)
    if team.league_id is None:
        nation = resolve_nation_for_team(db, team)
        if nation is None:
            return []
        from backend.models import CurrentSeasonState

        state = db.get(CurrentSeasonState, 1)
        season = state.season if state is not None else None
        from backend.nt_switch import national_pool_players

        return national_pool_players(db, nation.id, season)
    players = list(
        db.scalars(select(Player).where(and_(Player.team_id == team.id, Player.is_active.is_(True)))).all()
    )
    # SIM-301: reserve-list players sit behind active-roster caps for club games.
    from backend.roster_limits import active_players_only

    return active_players_only(players)
