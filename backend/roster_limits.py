"""
FILE GUIDE — SIM-301 roster limit enforcement
=============================================
Active vs reserve counts against the league (or resolved) rule pack.
Max 0 means no cap. Min 0 means no minimum. Never deletes players to meet a min.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import League, Player, Team
from backend.rule_pack import RulePack, pack_from_league

PITCHER_POSITIONS = frozenset({"SP", "RP", "CL"})
ROSTER_LIST_ACTIVE = "active"
ROSTER_LIST_RESERVE = "reserve"


class RosterLimitError(ValueError):
    """A roster move would break an active or reserve cap."""


@dataclass(frozen=True)
class RosterCounts:
    active_total: int = 0
    active_pitchers: int = 0
    active_hitters: int = 0
    reserve_total: int = 0


def player_roster_list(player: Player | None) -> str:
    raw = str(getattr(player, "roster_list", None) or ROSTER_LIST_ACTIVE).strip().lower()
    return ROSTER_LIST_RESERVE if raw == ROSTER_LIST_RESERVE else ROSTER_LIST_ACTIVE


def is_pitcher(player: Player) -> bool:
    return str(getattr(player, "position", "") or "").upper() in PITCHER_POSITIONS


def club_players(db: Session, team_id: int) -> list[Player]:
    return list(
        db.scalars(
            select(Player).where(
                and_(Player.team_id == int(team_id), Player.is_active.is_(True))
            )
        ).all()
    )


def count_roster(players: list[Player]) -> RosterCounts:
    active = [p for p in players if player_roster_list(p) == ROSTER_LIST_ACTIVE]
    reserve = [p for p in players if player_roster_list(p) == ROSTER_LIST_RESERVE]
    pitchers = [p for p in active if is_pitcher(p)]
    hitters = [p for p in active if not is_pitcher(p)]
    return RosterCounts(
        active_total=len(active),
        active_pitchers=len(pitchers),
        active_hitters=len(hitters),
        reserve_total=len(reserve),
    )


def pack_for_team(db: Session, team: Team | None) -> RulePack:
    if team is None or not getattr(team, "league_id", None):
        return RulePack()
    league = db.get(League, int(team.league_id))
    return pack_from_league(league)


def active_players_only(players: list[Player]) -> list[Player]:
    """Game-eligible club players (reserve sits out)."""
    return [p for p in players if player_roster_list(p) == ROSTER_LIST_ACTIVE]


def _cap_blocks(current: int, *, adding: int, cap: int) -> bool:
    if cap <= 0:
        return False
    return current + adding > cap


def validate_roster_addition(
    pack: RulePack,
    counts: RosterCounts,
    *,
    roster_list: str,
    as_pitcher: bool,
) -> None:
    """Raise RosterLimitError when adding one player would break a max cap."""
    target = ROSTER_LIST_RESERVE if roster_list == ROSTER_LIST_RESERVE else ROSTER_LIST_ACTIVE
    if target == ROSTER_LIST_RESERVE:
        if _cap_blocks(counts.reserve_total, adding=1, cap=pack.reserve_roster_max):
            raise RosterLimitError(
                f"Reserve roster is full ({counts.reserve_total}/{pack.reserve_roster_max})."
            )
        return

    if pack.roster_limit_mode == "split":
        if as_pitcher and _cap_blocks(counts.active_pitchers, adding=1, cap=pack.active_pitchers_max):
            raise RosterLimitError(
                f"Active pitcher limit reached ({counts.active_pitchers}/{pack.active_pitchers_max})."
            )
        if (not as_pitcher) and _cap_blocks(counts.active_hitters, adding=1, cap=pack.active_hitters_max):
            raise RosterLimitError(
                f"Active hitter limit reached ({counts.active_hitters}/{pack.active_hitters_max})."
            )
        return

    if _cap_blocks(counts.active_total, adding=1, cap=pack.active_roster_max):
        raise RosterLimitError(
            f"Active roster limit reached ({counts.active_total}/{pack.active_roster_max})."
        )


def validate_minimums(pack: RulePack, counts: RosterCounts) -> list[str]:
    """Return human-readable minimum violations. Empty means OK. Never deletes players."""
    problems: list[str] = []
    if pack.roster_limit_mode == "split":
        if pack.active_pitchers_min > 0 and counts.active_pitchers < pack.active_pitchers_min:
            problems.append(
                f"Need at least {pack.active_pitchers_min} active pitchers "
                f"(have {counts.active_pitchers})."
            )
        if pack.active_hitters_min > 0 and counts.active_hitters < pack.active_hitters_min:
            problems.append(
                f"Need at least {pack.active_hitters_min} active hitters "
                f"(have {counts.active_hitters})."
            )
        return problems
    if pack.active_roster_min > 0 and counts.active_total < pack.active_roster_min:
        problems.append(
            f"Need at least {pack.active_roster_min} active players "
            f"(have {counts.active_total})."
        )
    return problems


def assert_team_minimums(db: Session, team: Team) -> None:
    """Raise RosterLimitError when a club is under a configured minimum."""
    pack = pack_for_team(db, team)
    counts = count_roster(club_players(db, int(team.id)))
    problems = validate_minimums(pack, counts)
    if problems:
        raise RosterLimitError(" ".join(problems))


def choose_list_for_new_player(pack: RulePack, counts: RosterCounts, *, as_pitcher: bool) -> str:
    """Prefer active; spill to reserve when active is capped and reserve has room."""
    try:
        validate_roster_addition(pack, counts, roster_list=ROSTER_LIST_ACTIVE, as_pitcher=as_pitcher)
        return ROSTER_LIST_ACTIVE
    except RosterLimitError:
        validate_roster_addition(pack, counts, roster_list=ROSTER_LIST_RESERVE, as_pitcher=as_pitcher)
        return ROSTER_LIST_RESERVE


def set_player_roster_list(db: Session, player: Player, roster_list: str) -> Player:
    """Move a club player between active and reserve, enforcing caps."""
    target = ROSTER_LIST_RESERVE if str(roster_list).strip().lower() == ROSTER_LIST_RESERVE else ROSTER_LIST_ACTIVE
    if player.team_id is None:
        raise RosterLimitError("Free agents are not on a club roster list.")
    if player_roster_list(player) == target:
        return player
    team = db.get(Team, int(player.team_id))
    if team is None:
        raise RosterLimitError("Team not found.")
    pack = pack_for_team(db, team)
    others = [p for p in club_players(db, int(team.id)) if p.id != player.id]
    counts = count_roster(others)
    validate_roster_addition(pack, counts, roster_list=target, as_pitcher=is_pitcher(player))
    player.roster_list = target
    db.flush()
    return player


def enforce_sign_onto_team(db: Session, team: Team, player: Player) -> str:
    """
    Pick active/reserve for a signing and set player.roster_list.
    Raises RosterLimitError when both lists are capped out.
    """
    pack = pack_for_team(db, team)
    counts = count_roster(club_players(db, int(team.id)))
    target = choose_list_for_new_player(pack, counts, as_pitcher=is_pitcher(player))
    player.roster_list = target
    return target
