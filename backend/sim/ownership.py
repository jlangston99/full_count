"""
FILE GUIDE — franchise ownership (SIM-227)
==========================================
What this file does:
    A club can own other clubs in any league, including its own. The link is
    parent and child. Moving players between them is a trade-like roster move
    the parent can force even when nobody comes back. Open spots from that
    move are signed from the free-agent pool. When the parent and an owned
    club meet in a game, the parent wins.

Who calls it:
    Team edit (parent_team_id), POST /api/transactions/override/ownership-move,
    and the game sim before it plays a parent-versus-child meeting.

Not in this file: farm levels, call-ups, option years, or a draft.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Player, PlayerSeasonStats, Team
from backend.sim.free_agency import _best_free_agent, sign_player
from backend.team_scope import is_club_team
from backend.transaction_log import log_transaction


# Plain sentence stored on the game result when the parent meets a club it owns.
PARENT_ALWAYS_WINS = "The parent team always wins."


def set_parent_team(db: Session, child_id: int, parent_id: int | None) -> Team:
    """Point ``child_id`` at an owner, or clear the link when ``parent_id`` is null.

    The child may sit in any league. One parent may own many clubs. The chain
    cannot loop, and a club cannot own itself.
    """
    child = db.get(Team, int(child_id))
    if child is None:
        raise ValueError("Club not found.")
    if not is_club_team(child):
        raise ValueError("Only a club in a league can be owned.")
    if parent_id is None:
        child.parent_team_id = None
        db.flush()
        return child

    parent_id = int(parent_id)
    if parent_id == child.id:
        raise ValueError("A club cannot own itself.")
    parent = db.get(Team, parent_id)
    if parent is None:
        raise ValueError("Owner club not found.")
    if not is_club_team(parent):
        raise ValueError("Only a club in a league can own another club.")

    seen = {child.id}
    current: Team | None = parent
    while current is not None:
        if current.id in seen:
            raise ValueError("Ownership cannot loop back to the same club.")
        seen.add(current.id)
        if current.parent_team_id is None:
            break
        current = db.get(Team, current.parent_team_id)

    child.parent_team_id = parent.id
    db.flush()
    return child


def ownership_view(db: Session, team: Team) -> dict:
    """Parent and owned clubs for a team page."""
    parent = db.get(Team, team.parent_team_id) if team.parent_team_id else None
    children = list(
        db.scalars(
            select(Team).where(Team.parent_team_id == team.id).order_by(Team.name, Team.id)
        ).all()
    )
    return {
        "parent_team_id": team.parent_team_id,
        "parent_team": _club_brief(parent),
        "owned_teams": [_club_brief(child) for child in children if child is not None],
    }


def parent_child_meeting(home: Team, away: Team) -> tuple[Team, Team] | None:
    """Return ``(parent, child)`` when one club directly owns the other."""
    home_parent = getattr(home, "parent_team_id", None)
    away_parent = getattr(away, "parent_team_id", None)
    if home_parent is not None and int(home_parent) == int(away.id):
        return away, home
    if away_parent is not None and int(away_parent) == int(home.id):
        return home, away
    return None


def parent_win_scores(home: Team, away: Team) -> dict | None:
    """Score and plain result text for a parent-versus-child game. None otherwise."""
    meeting = parent_child_meeting(home, away)
    if meeting is None:
        return None
    parent, child = meeting
    parent_is_home = int(parent.id) == int(home.id)
    home_score = 1 if parent_is_home else 0
    away_score = 0 if parent_is_home else 1
    parent_label = _club_label(parent)
    child_label = _club_label(child)
    return {
        "parent_team_id": parent.id,
        "child_team_id": child.id,
        "home_score": home_score,
        "away_score": away_score,
        "result_note": PARENT_ALWAYS_WINS,
        "detail": f"{parent_label} owns {child_label}. {PARENT_ALWAYS_WINS}",
        "inning_scores": {
            "home": [home_score],
            "away": [away_score],
            "ended_reason": "parent_win",
            "result_note": PARENT_ALWAYS_WINS,
        },
    }


def execute_ownership_move(
    db: Session,
    *,
    season: int,
    from_team_id: int,
    to_team_id: int,
    player_ids_out: list[int],
    player_ids_in: list[int] | None = None,
    source: str = "commissioner",
) -> dict:
    """Move players between a parent and a club it owns.

    ``player_ids_out`` leave ``from_team_id``. ``player_ids_in`` leave
    ``to_team_id`` and may be empty: the parent can force that. Each club that
    loses more players than it receives signs free agents into those spots.
    """
    season = int(season)
    from_team_id = int(from_team_id)
    to_team_id = int(to_team_id)
    out_ids = [int(player_id) for player_id in player_ids_out]
    in_ids = [int(player_id) for player_id in (player_ids_in or [])]
    if from_team_id == to_team_id:
        raise ValueError("A roster move needs two different clubs.")
    if not out_ids and not in_ids:
        raise ValueError("Move at least one player.")
    if set(out_ids) & set(in_ids):
        raise ValueError("A player cannot be on both sides of a roster move.")

    from_team = _club(db, from_team_id)
    to_team = _club(db, to_team_id)
    parent, child = _require_parent_child(from_team, to_team)
    out_players = _players_on_club(db, out_ids, from_team)
    in_players = _players_on_club(db, in_ids, to_team)

    for player in out_players:
        _move_player(db, player, to_team_id, season)
    for player in in_players:
        _move_player(db, player, from_team_id, season)

    from_label = _club_label(from_team)
    to_label = _club_label(to_team)
    out_names = ", ".join(player.name for player in out_players)
    in_names = ", ".join(player.name for player in in_players)
    if out_players and in_players:
        headline = f"{from_label} send {out_names} to {to_label} for {in_names}"
    elif out_players:
        headline = f"{to_label} take {out_names} from {from_label}"
    else:
        headline = f"{from_label} take {in_names} from {to_label}"
    if len(headline) > 255:
        headline = headline[:252] + "..."
    detail = f"Parent forced roster move · {len(out_players)}-for-{len(in_players)}"
    if source == "commissioner":
        detail = f"Commissioner · {detail}"

    payload = {
        "from_team_ids": [from_team_id],
        "to_team_ids": [to_team_id],
        "from_team_name": from_label,
        "to_team_name": to_label,
        "parent_team_id": parent.id,
        "child_team_id": child.id,
        "players_out": [_player_payload(player, from_team_id, to_team_id) for player in out_players],
        "players_in": [_player_payload(player, to_team_id, from_team_id) for player in in_players],
    }
    anchor = out_players[0] if out_players else in_players[0]
    row = log_transaction(
        db,
        season=season,
        event_type="ownership_move",
        headline=headline,
        detail=detail,
        team_id=from_team_id,
        player_id=anchor.id,
        nation_id=anchor.nation_id,
        payload=payload,
        source=source,
    )
    db.flush()

    signings, unfilled = _fill_empty_spots(
        db,
        season=season,
        source=source,
        vacancies=[
            (from_team, [player.position for player in out_players], len(in_players)),
            (to_team, [player.position for player in in_players], len(out_players)),
        ],
    )
    return {
        "transaction_id": row.id,
        "headline": headline,
        "detail": detail,
        "season": season,
        "from_team_id": from_team_id,
        "to_team_id": to_team_id,
        "from_team_ids": [from_team_id],
        "to_team_ids": [to_team_id],
        "parent_team_id": parent.id,
        "child_team_id": child.id,
        "player_ids_out": out_ids,
        "player_ids_in": in_ids,
        "signings": signings,
        "unfilled_positions": unfilled,
        "payload": row.payload,
    }


def _fill_empty_spots(
    db: Session,
    *,
    season: int,
    source: str,
    vacancies: list[tuple[Team, list[str], int]],
) -> tuple[list[dict], list[dict]]:
    """Sign free agents for spots a move opened. Does not draft or generate players."""
    signings: list[dict] = []
    unfilled: list[dict] = []
    for team, departed_positions, arrived_count in vacancies:
        open_positions = departed_positions[arrived_count:]
        for position in open_positions:
            free_agent = _best_free_agent(db, position, season)
            if free_agent is None:
                unfilled.append({"team_id": team.id, "position": position})
                continue
            signed = sign_player(db, free_agent, team, season, source=source)
            signings.append(
                {
                    "team_id": team.id,
                    "player_id": signed["player_id"],
                    "position": position,
                    "name": free_agent.name,
                    "transaction_id": signed["transaction_id"],
                }
            )
    return signings, unfilled


def _require_parent_child(left: Team, right: Team) -> tuple[Team, Team]:
    """Return ``(parent, child)`` or reject a move between unrelated clubs."""
    if left.parent_team_id == right.id:
        return right, left
    if right.parent_team_id == left.id:
        return left, right
    raise ValueError("Players move only between a parent club and a club it owns.")


def _club(db: Session, team_id: int) -> Team:
    team = db.get(Team, team_id)
    if team is None:
        raise ValueError("Club not found.")
    if not is_club_team(team):
        raise ValueError("Roster moves are between club teams only.")
    return team


def _players_on_club(db: Session, player_ids: list[int], team: Team) -> list[Player]:
    if len(set(player_ids)) != len(player_ids):
        raise ValueError("A player is listed twice on the same side.")
    label = _club_label(team)
    players: list[Player] = []
    for player_id in player_ids:
        player = db.get(Player, player_id)
        if player is None:
            raise ValueError(f"Player {player_id} not found.")
        if not player.is_active or getattr(player, "player_status", "pro") != "pro":
            raise ValueError(f"{player.name} is not an active pro and cannot be moved.")
        if player.team_id != team.id:
            raise ValueError(f"{player.name} is not on {label}.")
        players.append(player)
    return players


def _move_player(db: Session, player: Player, new_team_id: int, season: int) -> None:
    old_team_id = player.team_id
    player.team_id = new_team_id
    if old_team_id is None:
        return
    stat_rows = db.scalars(
        select(PlayerSeasonStats).where(
            PlayerSeasonStats.player_id == player.id,
            PlayerSeasonStats.season.in_((int(season), int(season) + 1)),
            PlayerSeasonStats.team_id == old_team_id,
        )
    ).all()
    for stat in stat_rows:
        stat.team_id = new_team_id


def _player_payload(player: Player, from_team_id: int, to_team_id: int) -> dict:
    return {
        "player_id": player.id,
        "name": player.name,
        "position": player.position,
        "from_team_id": from_team_id,
        "to_team_id": to_team_id,
    }


def _club_brief(team: Team | None) -> dict | None:
    if team is None:
        return None
    return {
        "id": team.id,
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "league_id": team.league_id,
        "display_name": f"{team.name} {team.nick_name or ''}".strip(),
    }


def _club_label(team: Team) -> str:
    return f"{team.name} {team.nick_name}".strip()
