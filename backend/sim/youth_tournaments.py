# =============================================================================
# FILE GUIDE — backend/sim/youth_tournaments.py
# =============================================================================
# What this file does:
#   U18 and U21 national tournaments (SIM-228). Eligibility uses birth_date.
#   Rosters auto-pick the top amateurs per nation. A commissioner can replace
#   a nation's list. After the event, a small draft_stock_modifier nudge is
#   applied from the tournament stat line.
#
# In plain English:
#   Youth events use the same players as the rest of the world. Only amateurs
#   who are 15–18 (U18) or 15–21 (U21) on 31 December of that season can be
#   picked. There is no U15 tournament, template, or roster.
#
# Age-as-of rule:
#   Youth age is the completed years on 31 December of the tournament season
#   (the offseason of that year), from birth_date. age_year is inclusive: 18
#   means an 18-year-old on that date can play. The floor is 15 (SIM-229).
#   A player with no birth_date is given 1 January of (season − integer age)
#   so existing saves match the age column.
#
# Nation eligibility:
#   Birth nation is always a candidate. A secondary nation is a candidate when
#   heritage is set. The world national-team switch rule, including the by-year
#   lock, applies the same way it does for senior national teams. One player
#   can be on only one nation's roster in the same tournament.
# =============================================================================

from __future__ import annotations

import os
from datetime import date

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from backend.models import (
    Game,
    Nation,
    Player,
    PlayerSkills,
    PlayerTournamentStats,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
    YouthRosterSlot,
)
from backend.sim.career_curve import (
    MIN_PLAYER_AGE,
    YOUTH_EVENT_MAX_AGE,
    age_as_of_offseason,
    birth_date_for_season_age,
    offseason_cutoff,
    youth_event_max_age,
)
from backend.sim.development import TARGET_ROSTER_SHAPE

# Same 18-man shape the pro national pool uses to field a lineup.
ROSTER_CAP = len(TARGET_ROSTER_SHAPE)

AGE_BAND_TO_YEAR = {"u18": YOUTH_EVENT_MAX_AGE["U18"], "u21": YOUTH_EVENT_MAX_AGE["U21"]}

# Small on purpose. Draft AI (SIM-226) can read the float; this is not a ranking.
MVP_NUDGE = 0.10
STRONG_LINE_NUDGE = 0.05
EVENT_NUDGE_CAP = 0.15
STRONG_BATTING_PA = 8
STRONG_BATTING_OPS = 0.850
STRONG_PITCHING_IP = 3.0
STRONG_PITCHING_ERA = 3.00

AGE_AS_OF_RULE = (
    "Youth age is the player's age on 31 December of the tournament season "
    "(the offseason of that year), computed from birth_date. "
    "The cutoff includes that age: U18 is ages 15–18 and U21 is ages 15–21. "
    "There is no U15 event."
)
NATION_ELIGIBILITY_RULE = (
    "Birth nation is always a candidate. A secondary nation is a candidate when "
    "heritage is set. The world national-team switch rule, including the by-year "
    "lock, applies. A player can be on only one nation's roster in the same tournament."
)


def parse_age_band(value: object) -> str | None:
    """
    Normalize an authoring value to ``u18`` or ``u21``.

    Blank means the event is not a youth tournament. U15 is rejected.
    """
    if value is None:
        return None
    text = str(value).strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if text in {"", "none", "open", "null"}:
        return None
    if text in {"u15", "under15", "15"}:
        raise ValueError(
            "There is no U15 tournament. Youth events are U18 and U21 only."
        )
    if text in {"u18", "under18", "18"}:
        return "u18"
    if text in {"u21", "under21", "21"}:
        return "u21"
    raise ValueError(f"Unknown age band {value!r}. Use u18 or u21.")


def age_year_for_band(age_band: str) -> int:
    """Inclusive cutoff age. U15 raises inside ``youth_event_max_age``."""
    key = (age_band or "").strip().lower()
    if key not in AGE_BAND_TO_YEAR:
        raise ValueError(f"Unknown age band {age_band!r}. Use u18 or u21.")
    return int(youth_event_max_age(key.upper()))


def apply_age_band_from_payload(db: Session, tournament: Tournament, payload: dict) -> None:
    """Write age_band / age_year from an authoring payload. Omitting both leaves them."""
    if "age_band" not in payload and "age_year" not in payload:
        return
    band = parse_age_band(payload.get("age_band")) if "age_band" in payload else tournament.age_band
    if "age_year" in payload and payload.get("age_year") not in (None, ""):
        year = int(payload["age_year"])
        if year == 15:
            raise ValueError("There is no U15 tournament. Youth events are U18 and U21 only.")
        from_year = parse_age_band(f"u{year}")
        if "age_band" in payload and band is not None and from_year != band:
            raise ValueError("age_year must match the age band.")
        if band is None:
            band = from_year
    elif "age_band" not in payload:
        band = tournament.age_band
    if band is not None and (tournament.team_source or "") != "national":
        raise ValueError("U18 and U21 tournaments use national teams.")
    previous = tournament.age_band
    tournament.age_band = band
    tournament.age_year = age_year_for_band(band) if band else None
    if previous != band and tournament.id is not None:
        db.execute(delete(YouthRosterSlot).where(YouthRosterSlot.tournament_id == tournament.id))
        tournament.youth_stock_applied = False


def ensure_birth_date(player: Player, season: int) -> date:
    """Fill a missing birthday from the integer age so eligibility stays consistent."""
    if player.birth_date is None:
        player.birth_date = birth_date_for_season_age(int(player.age), int(season))
    return player.birth_date


def youth_age(player: Player, season: int) -> int:
    """Age on the offseason cutoff. Backfills birth_date when it is missing."""
    return age_as_of_offseason(ensure_birth_date(player, season), season)


def age_eligible(player: Player, tournament: Tournament) -> bool:
    """True for an active amateur inside the band, using birth_date. Never U15."""
    if (player.player_status or "pro") != "amateur" or not player.is_active:
        return False
    if not tournament.age_band:
        return False
    years = youth_age(player, tournament.season)
    if years < MIN_PLAYER_AGE:
        return False
    limit = tournament.age_year if tournament.age_year is not None else age_year_for_band(tournament.age_band)
    return years <= int(limit)


def _switch_policy(db: Session) -> tuple[str, int | None]:
    from backend.nt_switch import get_nt_switch_policy

    return get_nt_switch_policy(db)


def nation_eligible(
    db: Session,
    player: Player,
    nation_id: int,
    season: int,
    *,
    mode: str | None = None,
    param: int | None = None,
) -> bool:
    """Same national-team rules as a senior call-up, for this season."""
    from backend.roster_utils import player_eligible_for_nation

    if mode is None:
        mode, param = _switch_policy(db)
    return player_eligible_for_nation(
        player,
        nation_id,
        season=season,
        mode=mode,
        param=param,
    )


def _overalls(db: Session, player_ids: list[int], season: int) -> dict[int, int]:
    if not player_ids:
        return {}
    rows = db.scalars(
        select(PlayerSkills)
        .where(PlayerSkills.player_id.in_(player_ids))
        .order_by(PlayerSkills.season.desc())
    ).all()
    found: dict[int, int] = {}
    season_hit: set[int] = set()
    for row in rows:
        if row.season == season:
            found[row.player_id] = int(row.overall or 0)
            season_hit.add(row.player_id)
        elif row.player_id not in season_hit and row.player_id not in found:
            found[row.player_id] = int(row.overall or 0)
    return found


def _candidates(
    db: Session,
    tournament: Tournament,
    nation_id: int,
    *,
    mode: str,
    param: int | None,
) -> list[tuple[Player, int]]:
    """Eligible amateurs for one nation, best overall first."""
    players = list(
        db.scalars(
            select(Player).where(
                Player.player_status == "amateur",
                Player.is_active.is_(True),
                or_(Player.nation_id == nation_id, Player.secondary_nation_id == nation_id),
            )
        ).all()
    )
    eligible = [
        player
        for player in players
        if age_eligible(player, tournament)
        and nation_eligible(db, player, nation_id, tournament.season, mode=mode, param=param)
    ]
    overall = _overalls(db, [player.id for player in eligible], tournament.season)
    eligible.sort(key=lambda player: (-overall.get(player.id, 0), player.id))
    return [(player, overall.get(player.id, 0)) for player in eligible]


def _pick_top(ranked: list[tuple[Player, int]], *, blocked: set[int]) -> list[Player]:
    """Fill the 18-man shape by position, then leftover spots by overall. Cap at 18."""
    pool = [(player, overall) for player, overall in ranked if player.id not in blocked]
    picked: list[Player] = []
    used: set[int] = set()
    for position in TARGET_ROSTER_SHAPE:
        choice = next(
            (player for player, _overall in pool if player.id not in used and player.position == position),
            None,
        )
        if choice is None:
            continue
        picked.append(choice)
        used.add(choice.id)
        if len(picked) >= ROSTER_CAP:
            return picked
    for player, _overall in pool:
        if player.id in used:
            continue
        picked.append(player)
        used.add(player.id)
        if len(picked) >= ROSTER_CAP:
            break
    return picked


def _nations_for_tournament(db: Session, tournament: Tournament) -> list[tuple[Team, int]]:
    """National teams in the field, with their nation id. Config is used before entries exist."""
    from backend.nation_ratings import nation_id_for_team
    from backend.sim.national_entries import resolve_national_teams

    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    teams: list[Team] = []
    if stage is not None:
        entries = db.scalars(
            select(TournamentEntry)
            .where(TournamentEntry.stage_id == stage.id)
            .order_by(TournamentEntry.seed, TournamentEntry.id)
        ).all()
        seen: set[int] = set()
        for entry in entries:
            if entry.team_id in seen:
                continue
            team = db.get(Team, entry.team_id)
            if team is not None:
                teams.append(team)
                seen.add(team.id)
    if not teams:
        teams = [team for team, _seed, _group in resolve_national_teams(db, tournament)]
    resolved: list[tuple[Team, int]] = []
    for team in teams:
        nation_id = nation_id_for_team(db, team)
        if nation_id is not None:
            resolved.append((team, nation_id))
    return resolved


def _replace_slots(
    db: Session,
    tournament: Tournament,
    team_id: int,
    players: list[Player],
    *,
    commissioner_pick: bool,
) -> None:
    db.execute(
        delete(YouthRosterSlot).where(
            YouthRosterSlot.tournament_id == tournament.id,
            YouthRosterSlot.team_id == team_id,
        )
    )
    db.flush()
    for player in players:
        db.add(
            YouthRosterSlot(
                tournament_id=tournament.id,
                team_id=team_id,
                player_id=player.id,
                commissioner_pick=commissioner_pick,
            )
        )
    db.flush()


def build_age_group_roster(
    db: Session,
    tournament: Tournament,
    nation_id: int,
    *,
    force: bool = False,
) -> list[Player]:
    """
    Auto-pick the top eligible amateurs for one nation.

    Leaves a commissioner edit in place unless ``force`` is set. Players already
    slotted for another nation in this tournament are skipped.
    """
    if not tournament.age_band:
        raise ValueError("This tournament has no youth age band.")
    from backend.sim.national_entries import get_or_create_national_team

    nation = db.get(Nation, nation_id)
    if nation is None:
        raise ValueError(f"Nation {nation_id} not found.")
    team = get_or_create_national_team(db, nation)
    existing = list(
        db.scalars(
            select(YouthRosterSlot).where(
                YouthRosterSlot.tournament_id == tournament.id,
                YouthRosterSlot.team_id == team.id,
            )
        ).all()
    )
    # Keep the saved list, including a commissioner edit, until an explicit reset.
    if existing and not force:
        return _players_for_slots(db, existing)
    mode, param = _switch_policy(db)
    taken = set(
        db.scalars(
            select(YouthRosterSlot.player_id).where(
                YouthRosterSlot.tournament_id == tournament.id,
                YouthRosterSlot.team_id != team.id,
            )
        ).all()
    )
    picked = _pick_top(_candidates(db, tournament, nation_id, mode=mode, param=param), blocked=taken)
    _replace_slots(db, tournament, team.id, picked, commissioner_pick=False)
    return picked


def ensure_youth_rosters(db: Session, tournament: Tournament, *, force: bool = False) -> None:
    """Build any missing auto rosters for the nations in this youth event."""
    if not tournament.age_band:
        return
    if os.environ.get("OOTP_SIM_WORKER_READONLY") == "1":
        return
    for _team, nation_id in _nations_for_tournament(db, tournament):
        build_age_group_roster(db, tournament, nation_id, force=force)


def ensure_rosters_for_games(db: Session, games: list[Game]) -> None:
    """Make sure youth games about to be simulated have rosters saved."""
    if not games or os.environ.get("OOTP_SIM_WORKER_READONLY") == "1":
        return
    tournament_ids = {game.tournament_id for game in games if game.tournament_id}
    if not tournament_ids:
        return
    for tournament in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all():
        if tournament.age_band:
            ensure_youth_rosters(db, tournament)


def set_commissioner_roster(
    db: Session,
    tournament: Tournament,
    team_id: int,
    player_ids: list[int],
) -> list[Player]:
    """Replace one nation's auto picks. Every id must be an eligible amateur."""
    if not tournament.age_band:
        raise ValueError("This tournament has no youth age band.")
    from backend.nation_ratings import nation_id_for_team

    team = db.get(Team, team_id)
    if team is None:
        raise ValueError("National team not found.")
    nation_id = nation_id_for_team(db, team)
    if nation_id is None:
        raise ValueError("Youth rosters are national teams only.")
    ordered: list[int] = []
    seen: set[int] = set()
    for raw in player_ids:
        player_id = int(raw)
        if player_id in seen:
            continue
        seen.add(player_id)
        ordered.append(player_id)
    if len(ordered) > ROSTER_CAP:
        raise ValueError(f"A youth roster holds at most {ROSTER_CAP} players.")
    if not ordered:
        raise ValueError("Pick at least one eligible amateur, or reset to the automatic roster.")
    mode, param = _switch_policy(db)
    players: list[Player] = []
    for player_id in ordered:
        player = db.get(Player, player_id)
        if player is None:
            raise ValueError(f"Player {player_id} not found.")
        if not age_eligible(player, tournament):
            raise ValueError(f"{player.name} is not age-eligible for this event.")
        if not nation_eligible(db, player, nation_id, tournament.season, mode=mode, param=param):
            raise ValueError(f"{player.name} is not eligible for this nation.")
        other = db.scalar(
            select(YouthRosterSlot).where(
                YouthRosterSlot.tournament_id == tournament.id,
                YouthRosterSlot.player_id == player.id,
                YouthRosterSlot.team_id != team.id,
            )
        )
        if other is not None and other.commissioner_pick:
            raise ValueError(f"{player.name} is already on another nation's commissioner roster.")
        if other is not None:
            db.delete(other)
        players.append(player)
    db.flush()
    _replace_slots(db, tournament, team.id, players, commissioner_pick=True)
    return players


def _players_for_slots(db: Session, slots: list[YouthRosterSlot]) -> list[Player]:
    if not slots:
        return []
    by_id = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_([slot.player_id for slot in slots]))).all()
    }
    return [by_id[slot.player_id] for slot in slots if slot.player_id in by_id]


def roster_players_for_team(db: Session, tournament: Tournament, team_id: int) -> list[Player]:
    slots = list(
        db.scalars(
            select(YouthRosterSlot)
            .where(
                YouthRosterSlot.tournament_id == tournament.id,
                YouthRosterSlot.team_id == team_id,
            )
            .order_by(YouthRosterSlot.id)
        ).all()
    )
    return _players_for_slots(db, slots)


def roster_players_for_game_team(db: Session, game: Game, team: Team) -> list[Player] | None:
    """
    Amateurs for a youth-tournament game.

    Returns None when the game is not a U18/U21 event so the senior pool is used.
    """
    if team is None:
        return None
    tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
    if tournament is None or not tournament.age_band:
        return None
    ensure_youth_rosters(db, tournament)
    players = roster_players_for_team(db, tournament, team.id)
    if not players:
        raise ValueError(f"No age-eligible amateurs for {team.name} in {tournament.name}.")
    return players


def _batting_ops(row: PlayerTournamentStats) -> float:
    ab = int(row.ab or 0)
    hits = int(row.hits or 0)
    walks = int(row.bb or 0)
    hbp = int(row.hbp or 0)
    sf = int(row.sf or 0)
    plate = int(row.pa or 0) or (ab + walks + hbp + sf)
    if plate <= 0 or ab <= 0:
        return 0.0
    total_bases = hits + int(row.doubles or 0) + 2 * int(row.triples or 0) + 3 * int(row.hr or 0)
    return (hits + walks + hbp) / plate + total_bases / ab


def _earned_run_average(row: PlayerTournamentStats) -> float | None:
    innings = float(row.ip or 0.0)
    if innings <= 0:
        return None
    if row.era:
        return float(row.era)
    return (int(row.er or 0) * 9.0) / innings


def apply_draft_stock_nudges(db: Session, tournament: Tournament) -> dict:
    """
    Bump draft_stock_modifier once after a youth event.

    MVP (best batting line, or best earned-run average if nobody qualifies at the
    plate) adds 0.10. A strong batting line or a strong pitching line adds 0.05.
    The two can stack, capped at 0.15 for this event.
    """
    if not tournament.age_band or tournament.youth_stock_applied:
        return {"applied": False, "players": 0}
    rostered = set(
        db.scalars(
            select(YouthRosterSlot.player_id).where(YouthRosterSlot.tournament_id == tournament.id)
        ).all()
    )
    rows = [
        row
        for row in db.scalars(
            select(PlayerTournamentStats).where(PlayerTournamentStats.tournament_id == tournament.id)
        ).all()
        if row.player_id in rostered
    ]
    deltas: dict[int, float] = {}

    def add(player_id: int, amount: float) -> None:
        deltas[player_id] = min(EVENT_NUDGE_CAP, deltas.get(player_id, 0.0) + amount)

    batters = [row for row in rows if int(row.pa or 0) >= STRONG_BATTING_PA]
    pitchers = [row for row in rows if float(row.ip or 0.0) >= STRONG_PITCHING_IP]
    if batters:
        mvp = max(batters, key=lambda row: (_batting_ops(row), int(row.hr or 0), -row.player_id))
        add(mvp.player_id, MVP_NUDGE)
    elif pitchers:
        mvp = min(
            pitchers,
            key=lambda row: (_earned_run_average(row) if _earned_run_average(row) is not None else 99.0, row.player_id),
        )
        add(mvp.player_id, MVP_NUDGE)
    for row in batters:
        if _batting_ops(row) >= STRONG_BATTING_OPS:
            add(row.player_id, STRONG_LINE_NUDGE)
    for row in pitchers:
        era = _earned_run_average(row)
        if era is not None and era <= STRONG_PITCHING_ERA:
            add(row.player_id, STRONG_LINE_NUDGE)
    for player_id, amount in deltas.items():
        player = db.get(Player, player_id)
        if player is None:
            continue
        player.draft_stock_modifier = float(player.draft_stock_modifier or 0.0) + amount
    tournament.youth_stock_applied = True
    db.flush()
    return {"applied": True, "players": len(deltas)}


def roster_preview(db: Session, tournament: Tournament) -> dict:
    """Rosters plus the eligible pool, for the commissioner screen before sim."""
    if not tournament.age_band:
        raise ValueError("This tournament has no youth age band.")
    ensure_youth_rosters(db, tournament)
    mode, param = _switch_policy(db)
    nations: list[dict] = []
    for team, nation_id in _nations_for_tournament(db, tournament):
        nation = db.get(Nation, nation_id)
        slots = list(
            db.scalars(
                select(YouthRosterSlot)
                .where(
                    YouthRosterSlot.tournament_id == tournament.id,
                    YouthRosterSlot.team_id == team.id,
                )
                .order_by(YouthRosterSlot.id)
            ).all()
        )
        selected_ids = [slot.player_id for slot in slots]
        selected = {player.id: player for player in _players_for_slots(db, slots)}
        overall = _overalls(db, selected_ids, tournament.season)
        ranked = _candidates(db, tournament, nation_id, mode=mode, param=param)
        taken_elsewhere = set(
            db.scalars(
                select(YouthRosterSlot.player_id).where(
                    YouthRosterSlot.tournament_id == tournament.id,
                    YouthRosterSlot.team_id != team.id,
                )
            ).all()
        )
        nations.append(
            {
                "team_id": team.id,
                "team_name": team.name,
                "nation_id": nation_id,
                "nation_name": nation.name if nation else team.name,
                "commissioner_edited": any(slot.commissioner_pick for slot in slots),
                "players": [
                    _player_row(selected[player_id], tournament, overall.get(player_id, 0))
                    for player_id in selected_ids
                    if player_id in selected
                ],
                "eligible": [
                    _player_row(player, tournament, rating)
                    for player, rating in ranked
                    if player.id not in taken_elsewhere
                ],
            }
        )
    return {
        "tournament_id": tournament.id,
        "age_band": tournament.age_band,
        "age_year": tournament.age_year,
        "cutoff_date": offseason_cutoff(tournament.season).isoformat(),
        "roster_cap": ROSTER_CAP,
        "age_as_of_rule": AGE_AS_OF_RULE,
        "nation_eligibility_rule": NATION_ELIGIBILITY_RULE,
        "rosters": nations,
    }


def _player_row(player: Player, tournament: Tournament, overall: int) -> dict:
    born = ensure_birth_date(player, tournament.season)
    return {
        "id": player.id,
        "name": player.name,
        "position": player.position,
        "age": youth_age(player, tournament.season),
        "stored_age": player.age,
        "birth_date": born.isoformat(),
        "overall": overall,
        "player_status": player.player_status,
        "nation_id": player.nation_id,
        "secondary_nation_id": player.secondary_nation_id,
    }
