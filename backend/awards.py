"""
FILE GUIDE — season award formulas and persistence (SIM-234)
============================================================
Computes MVP / Cy Young / ROTY / Gold Glove / Silver Slugger from existing
batting and pitching lines, persists SeasonAward rows, and exposes a
commissioner-readable formula document.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from backend.enums import SeasonAwardType
from backend.models import (
    League,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    PlayerTournamentStats,
    SeasonAward,
    SimulationResult,
    Team,
    TeamSeasonHistory,
    Tournament,
)
from backend.serializers import team_payload
from backend.sql_chunks import iter_id_chunks

# Pitcher positions: Gold Glove only (no Silver Slugger).
_PITCHER_POSITIONS = frozenset({"SP", "RP", "CL"})
_OF_POSITIONS = frozenset({"LF", "CF", "RF", "OF"})
_INFIELD_SLOTS = ("C", "1B", "2B", "SS", "3B")

# Bump when slot rules or prestige order change so stored rows are recomputed once.
AWARD_FORMULA_VERSION = 2
# MVP, Cy Young, ROTY, then Silver Slugger, then Gold Glove.
# Within positional awards: P, C, 1B, 2B, SS, 3B, CF, OF, OF, DH.
_AWARD_TYPE_PRESTIGE = {
    SeasonAwardType.MVP: 0,
    SeasonAwardType.CY_YOUNG: 1,
    SeasonAwardType.ROTY: 2,
    SeasonAwardType.SILVER_SLUGGER: 3,
    SeasonAwardType.GOLD_GLOVE: 4,
}
_POSITION_PRESTIGE = {
    "": 0,
    "P": 0,
    "C": 1,
    "1B": 2,
    "2B": 3,
    "SS": 4,
    "3B": 5,
    "CF": 6,
    "OF": 7,
    "DH": 8,
}

# Transparent formula documentation for commissioners (also returned by API).
# Dict order matches prestige: MVP, Cy Young, ROTY, Silver Slugger, Gold Glove.
AWARD_FORMULA_DOCS: dict[str, dict[str, Any]] = {
    SeasonAwardType.MVP: {
        "label": "Most Valuable Player",
        "eligibility": "Non-pitchers meeting minimum PA (scaled to league schedule length).",
        "score": "OPS+ × 1.0 + team finish bonus + RBI × 0.12 + HR × 0.35 + SB × 0.08",
        "team_finish_bonus": "max(0, 22 − final_standing × 2); missing standing → 0",
        "notes": "No WAR until fielding exists. One winner per league/tournament.",
    },
    SeasonAwardType.CY_YOUNG: {
        "label": "Cy Young",
        "eligibility": "Pitchers (SP/RP/CL) meeting minimum IP (scaled to schedule).",
        "score": "ERA+ × 1.0 + wins × 4.0 + SO × 0.08 − WHIP × 18 − losses × 1.5",
        "notes": "One winner per league/tournament.",
    },
    SeasonAwardType.ROTY: {
        "label": "Rookie of the Year",
        "eligibility": (
            "Players with no prior season of games>0, or age ≤ debut_age + 1. "
            "Hitters use MVP score; pitchers use Cy Young score. Highest score wins."
        ),
        "notes": "One winner per league/tournament.",
    },
    SeasonAwardType.SILVER_SLUGGER: {
        "label": "Silver Slugger",
        "eligibility": (
            "Minimum PA. One winner each at C, 1B, 2B, SS, 3B, and DH, "
            "plus two outfielders (LF/CF/RF). No pitcher."
        ),
        "score": "OPS+ × 1.0 + HR × 0.4 + RBI × 0.1",
        "notes": "DH is Silver Slugger only. Outfield has two winners and does not reserve CF.",
    },
    SeasonAwardType.GOLD_GLOVE: {
        "label": "Gold Glove",
        "eligibility": (
            "Pitchers (SP/RP/CL) meeting minimum IP, plus one each at C/1B/2B/SS/3B meeting minimum PA. "
            "Outfield: three winners — the best qualified CF, then the two best remaining LF/CF/RF."
        ),
        "score": (
            "Fielders: defense × 1.2 − errors × 4.0 + PA/50. "
            "Pitchers: defense × 1.2 − errors × 4.0 + IP/10. "
            "Defense from PlayerSkills that season, else 50."
        ),
        "notes": (
            "Pitcher is Gold Glove only. One of the three outfield Gold Gloves must be a CF. "
            "No DH. No advanced fielding metrics yet."
        ),
    },
}

AWARD_TYPE_LABELS = {
    SeasonAwardType.MVP: "MVP",
    SeasonAwardType.CY_YOUNG: "Cy Young",
    SeasonAwardType.ROTY: "Rookie of the Year",
    SeasonAwardType.GOLD_GLOVE: "Gold Glove",
    SeasonAwardType.SILVER_SLUGGER: "Silver Slugger",
}


@dataclass
class _Candidate:
    player: Player
    stats: Any
    team_id: int | None
    final_standing: int | None
    defense: int
    is_rookie: bool


def _slot_key(
    *,
    league_id: int | None,
    tournament_id: int | None,
    season: int,
    award_type: str,
    position: str,
    slot_rank: int = 0,
) -> str:
    rank = f":{int(slot_rank)}" if slot_rank else ""
    if tournament_id is not None:
        return f"tournament:{tournament_id}:{season}:{award_type}:{position or ''}{rank}"
    return f"league:{league_id}:{season}:{award_type}:{position or ''}{rank}"


def _is_outfielder(position: str | None) -> bool:
    return bool(position) and position in _OF_POSITIONS


def _row_slot_rank(row: SeasonAward) -> int:
    snap = row.formula_snapshot if isinstance(row.formula_snapshot, dict) else {}
    try:
        return int(snap.get("slot_rank") or 0)
    except (TypeError, ValueError):
        return 0


def award_row_sort_key(row: SeasonAward, *, season_desc: bool = False) -> tuple:
    """Prestige order: MVP, Cy Young, ROTY, Silver Slugger, Gold Glove, then position."""
    prestige = (
        _AWARD_TYPE_PRESTIGE.get(row.award_type, 50),
        _POSITION_PRESTIGE.get(row.position or "", 40),
        _row_slot_rank(row),
        row.id or 0,
    )
    if season_desc:
        return (-int(row.season or 0),) + prestige
    return prestige


def _winner_sort_key(item: dict[str, Any]) -> tuple:
    return (
        _AWARD_TYPE_PRESTIGE.get(item.get("award_type"), 50),
        _POSITION_PRESTIGE.get(item.get("position") or "", 40),
        int(item.get("slot_rank") or 0),
        int(item.get("player_id") or 0),
    )


def _min_thresholds(schedule_games: int) -> tuple[int, float]:
    """PA / IP floors scaled to how long the league season was."""
    games = max(int(schedule_games or 0), 1)
    min_pa = max(10, int(games * 2.0))
    min_ip = max(5.0, round(games * 0.5, 1))
    return min_pa, min_ip


def _schedule_games_for_league(db: Session, *, league_id: int, season: int) -> int:
    rows = db.scalars(
        select(TeamSeasonHistory).where(
            and_(TeamSeasonHistory.league_id == league_id, TeamSeasonHistory.season == season)
        )
    ).all()
    if not rows:
        return 0
    return max((row.wins or 0) + (row.losses or 0) for row in rows)


def _finish_bonus(final_standing: int | None) -> float:
    if final_standing is None:
        return 0.0
    return float(max(0, 22 - int(final_standing) * 2))


def _mvp_score(candidate: _Candidate) -> float:
    stats = candidate.stats
    return (
        float(stats.ops_plus or 0) * 1.0
        + _finish_bonus(candidate.final_standing)
        + float(stats.rbi or 0) * 0.12
        + float(stats.hr or 0) * 0.35
        + float(stats.sb or 0) * 0.08
    )


def _cy_score(candidate: _Candidate) -> float:
    stats = candidate.stats
    return (
        float(stats.era_plus or 0) * 1.0
        + float(stats.w or 0) * 4.0
        + float(stats.so or 0) * 0.08
        - float(stats.whip or 0) * 18.0
        - float(stats.l or 0) * 1.5
    )


def _gg_score(candidate: _Candidate) -> float:
    stats = candidate.stats
    defense = float(candidate.defense) * 1.2 - float(stats.errors or 0) * 4.0
    if candidate.player.position in _PITCHER_POSITIONS:
        return defense + float(getattr(stats, "ip", 0) or 0) / 10.0
    return defense + float(getattr(stats, "pa", 0) or 0) / 50.0


def _ss_score(candidate: _Candidate) -> float:
    stats = candidate.stats
    return float(stats.ops_plus or 0) * 1.0 + float(stats.hr or 0) * 0.4 + float(stats.rbi or 0) * 0.1


def _rank_key(candidate: _Candidate, score: float) -> tuple:
    """Higher score wins; ties break on OPS+, ERA+, then lower player id."""
    stats = candidate.stats
    return (
        -score,
        -float(getattr(stats, "ops_plus", 0) or 0),
        -float(getattr(stats, "era_plus", 0) or 0),
        candidate.player.id,
    )


def _ranked(candidates: list[_Candidate], score_fn) -> list[tuple[_Candidate, float]]:
    ranked = [(candidate, score_fn(candidate)) for candidate in candidates]
    ranked.sort(key=lambda item: _rank_key(item[0], item[1]))
    return ranked


def _pick_best(candidates: list[_Candidate], score_fn) -> tuple[_Candidate, float] | None:
    ranked = _ranked(candidates, score_fn)
    return ranked[0] if ranked else None


def _pick_top(candidates: list[_Candidate], score_fn, limit: int) -> list[tuple[_Candidate, float]]:
    if limit <= 0:
        return []
    return _ranked(candidates, score_fn)[:limit]


def _is_rookie(db: Session, player: Player, season: int) -> bool:
    prior = db.scalar(
        select(PlayerSeasonStats.id).where(
            and_(
                PlayerSeasonStats.player_id == player.id,
                PlayerSeasonStats.season < season,
                PlayerSeasonStats.games > 0,
            )
        ).limit(1)
    )
    if prior is None:
        return True
    return int(player.age or 99) <= int(player.debut_age or 99) + 1


def _defense_by_player(db: Session, player_ids: set[int], season: int) -> dict[int, int]:
    if not player_ids:
        return {}
    defense: dict[int, int] = {}
    for chunk in iter_id_chunks(player_ids):
        rows = db.scalars(
            select(PlayerSkills).where(
                and_(PlayerSkills.player_id.in_(chunk), PlayerSkills.season == season)
            )
        ).all()
        defense.update({row.player_id: int(row.defense or 50) for row in rows})
    return defense


def _league_candidates(db: Session, *, league_id: int, season: int) -> tuple[list[_Candidate], int, float]:
    history_rows = db.scalars(
        select(TeamSeasonHistory).where(
            and_(TeamSeasonHistory.league_id == league_id, TeamSeasonHistory.season == season)
        )
    ).all()
    team_ids = {row.team_id for row in history_rows if row.team_id is not None}
    standing_by_team = {row.team_id: row.final_standing for row in history_rows}
    schedule_games = _schedule_games_for_league(db, league_id=league_id, season=season)
    min_pa, min_ip = _min_thresholds(schedule_games)
    if not team_ids:
        return [], min_pa, min_ip

    stats_rows = db.execute(
        select(PlayerSeasonStats, Player)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(
            and_(PlayerSeasonStats.season == season, PlayerSeasonStats.team_id.in_(team_ids))
        )
    ).all()
    player_ids = {player.id for _, player in stats_rows}
    defense = _defense_by_player(db, player_ids, season)
    candidates: list[_Candidate] = []
    for stats, player in stats_rows:
        candidates.append(
            _Candidate(
                player=player,
                stats=stats,
                team_id=stats.team_id,
                final_standing=standing_by_team.get(stats.team_id),
                defense=defense.get(player.id, 50),
                is_rookie=_is_rookie(db, player, season),
            )
        )
    return candidates, min_pa, min_ip


def _tournament_candidates(db: Session, tournament: Tournament) -> tuple[list[_Candidate], int, float]:
    stats_rows = db.execute(
        select(PlayerTournamentStats, Player)
        .join(Player, Player.id == PlayerTournamentStats.player_id)
        .where(PlayerTournamentStats.tournament_id == tournament.id)
    ).all()
    # Scale mins to tournament length via max games in the event.
    max_games = max((int(stats.games or 0) for stats, _ in stats_rows), default=0)
    schedule_games = max(max_games, 1)
    min_pa, min_ip = _min_thresholds(schedule_games)
    player_ids = {player.id for _, player in stats_rows}
    defense = _defense_by_player(db, player_ids, tournament.season)
    candidates: list[_Candidate] = []
    for stats, player in stats_rows:
        candidates.append(
            _Candidate(
                player=player,
                stats=stats,
                team_id=stats.team_id,
                final_standing=None,
                defense=defense.get(player.id, 50),
                is_rookie=_is_rookie(db, player, tournament.season),
            )
        )
    return candidates, min_pa, min_ip


def _winner_payload(
    *,
    award_type: str,
    candidate: _Candidate,
    score: float,
    position: str,
    min_pa: int,
    min_ip: float,
    extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stats = candidate.stats
    snapshot: dict[str, Any] = {
        "score": round(score, 3),
        "min_pa": min_pa,
        "min_ip": min_ip,
        "ops_plus": getattr(stats, "ops_plus", None),
        "era_plus": getattr(stats, "era_plus", None),
        "pa": getattr(stats, "pa", None),
        "ip": getattr(stats, "ip", None),
        "hr": getattr(stats, "hr", None),
        "rbi": getattr(stats, "rbi", None),
        "w": getattr(stats, "w", None),
        "so": getattr(stats, "so", None),
        "whip": getattr(stats, "whip", None),
        "errors": getattr(stats, "errors", None),
        "defense": candidate.defense,
        "final_standing": candidate.final_standing,
        "team_finish_bonus": _finish_bonus(candidate.final_standing),
        "formula": AWARD_FORMULA_DOCS.get(award_type, {}),
        "formula_version": AWARD_FORMULA_VERSION,
    }
    slot_rank = int((extras or {}).get("slot_rank") or 0)
    if extras:
        snapshot.update(extras)
    return {
        "award_type": award_type,
        "position": position or "",
        "slot_rank": slot_rank,
        "player_id": candidate.player.id,
        "player_name": candidate.player.name,
        "team_id": candidate.team_id,
        "formula_snapshot": snapshot,
    }


def _compute_award_winners(
    candidates: list[_Candidate],
    *,
    min_pa: int,
    min_ip: float,
) -> list[dict[str, Any]]:
    winners: list[dict[str, Any]] = []

    hitters = [
        c
        for c in candidates
        if (
            c.player.position not in _PITCHER_POSITIONS or bool(getattr(c.player, "is_two_way", False))
        )
        and int(getattr(c.stats, "pa", 0) or 0) >= min_pa
    ]
    pitchers = [
        c
        for c in candidates
        if (
            c.player.position in _PITCHER_POSITIONS or bool(getattr(c.player, "is_two_way", False))
        )
        and float(getattr(c.stats, "ip", 0) or 0) >= min_ip
    ]

    mvp = _pick_best(hitters, _mvp_score)
    if mvp:
        winners.append(
            _winner_payload(
                award_type=SeasonAwardType.MVP,
                candidate=mvp[0],
                score=mvp[1],
                position="",
                min_pa=min_pa,
                min_ip=min_ip,
            )
        )

    cy = _pick_best(pitchers, _cy_score)
    if cy:
        winners.append(
            _winner_payload(
                award_type=SeasonAwardType.CY_YOUNG,
                candidate=cy[0],
                score=cy[1],
                position="",
                min_pa=min_pa,
                min_ip=min_ip,
            )
        )

    rookie_pool: list[tuple[_Candidate, float]] = []
    for candidate in candidates:
        if not candidate.is_rookie:
            continue
        if candidate.player.position in _PITCHER_POSITIONS:
            if float(getattr(candidate.stats, "ip", 0) or 0) < min_ip:
                continue
            rookie_pool.append((candidate, _cy_score(candidate)))
        else:
            if int(getattr(candidate.stats, "pa", 0) or 0) < min_pa:
                continue
            rookie_pool.append((candidate, _mvp_score(candidate)))
    if rookie_pool:
        rookie_pool.sort(key=lambda item: (-item[1], item[0].player.id))
        best_rookie, score = rookie_pool[0]
        winners.append(
            _winner_payload(
                award_type=SeasonAwardType.ROTY,
                candidate=best_rookie,
                score=score,
                position="",
                min_pa=min_pa,
                min_ip=min_ip,
                extras={"scoring_track": "pitching" if best_rookie.player.position in _PITCHER_POSITIONS else "batting"},
            )
        )

    def _add(award_type: str, picked: tuple[_Candidate, float] | None, position: str, slot_rank: int = 0) -> None:
        if not picked:
            return
        winners.append(
            _winner_payload(
                award_type=award_type,
                candidate=picked[0],
                score=picked[1],
                position=position,
                min_pa=min_pa,
                min_ip=min_ip,
                extras={"slot_rank": slot_rank} if slot_rank else None,
            )
        )

    # Silver Slugger before Gold Glove (prestige). DH is SS only; pitchers are not eligible.
    for slot in _INFIELD_SLOTS:
        _add(
            SeasonAwardType.SILVER_SLUGGER,
            _pick_best([c for c in hitters if c.player.position == slot], _ss_score),
            slot,
        )
    of_hitters = [c for c in hitters if _is_outfielder(c.player.position)]
    for rank, picked in enumerate(_pick_top(of_hitters, _ss_score, 2), start=1):
        _add(SeasonAwardType.SILVER_SLUGGER, picked, "OF", slot_rank=rank)
    _add(
        SeasonAwardType.SILVER_SLUGGER,
        _pick_best([c for c in hitters if c.player.position == "DH"], _ss_score),
        "DH",
    )

    # Gold Glove: pitcher only at P; one reserved CF; two more OF from the rest.
    gg_pitchers = [
        c
        for c in candidates
        if c.player.position in _PITCHER_POSITIONS and float(getattr(c.stats, "ip", 0) or 0) >= min_ip
    ]
    _add(SeasonAwardType.GOLD_GLOVE, _pick_best(gg_pitchers, _gg_score), "P")
    for slot in _INFIELD_SLOTS:
        _add(
            SeasonAwardType.GOLD_GLOVE,
            _pick_best([c for c in hitters if c.player.position == slot], _gg_score),
            slot,
        )
    cf_winner = _pick_best([c for c in hitters if c.player.position == "CF"], _gg_score)
    _add(SeasonAwardType.GOLD_GLOVE, cf_winner, "CF")
    cf_winner_id = cf_winner[0].player.id if cf_winner else None
    remaining_of = [
        c for c in of_hitters if c.player.id != cf_winner_id
    ]
    for rank, picked in enumerate(_pick_top(remaining_of, _gg_score, 2), start=1):
        _add(SeasonAwardType.GOLD_GLOVE, picked, "OF", slot_rank=rank)

    winners.sort(key=_winner_sort_key)
    return winners


def _persist_winners(
    db: Session,
    *,
    season: int,
    league_id: int | None,
    tournament_id: int | None,
    winners: list[dict[str, Any]],
) -> list[SeasonAward]:
    if league_id is not None:
        db.execute(
            delete(SeasonAward).where(
                and_(
                    SeasonAward.league_id == league_id,
                    SeasonAward.season == season,
                    SeasonAward.tournament_id.is_(None),
                )
            )
        )
    if tournament_id is not None:
        db.execute(delete(SeasonAward).where(SeasonAward.tournament_id == tournament_id))
    db.flush()

    rows: list[SeasonAward] = []
    for winner in winners:
        row = SeasonAward(
            slot_key=_slot_key(
                league_id=league_id,
                tournament_id=tournament_id,
                season=season,
                award_type=winner["award_type"],
                position=winner.get("position") or "",
                slot_rank=int(winner.get("slot_rank") or 0),
            ),
            league_id=league_id,
            tournament_id=tournament_id,
            season=season,
            award_type=winner["award_type"],
            position=winner.get("position") or "",
            player_id=winner["player_id"],
            team_id=winner.get("team_id"),
            formula_snapshot=winner.get("formula_snapshot") or {},
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def award_payload(row: SeasonAward, *, player: Player | None = None, team: Team | None = None, league: League | None = None) -> dict[str, Any]:
    """Serialize one SeasonAward for API / almanac / news."""
    label = AWARD_TYPE_LABELS.get(row.award_type, row.award_type)
    if row.position:
        label = f"{label} ({row.position})"
    return {
        "id": row.id,
        "league_id": row.league_id,
        "tournament_id": row.tournament_id,
        "season": row.season,
        "award_type": row.award_type,
        "award_label": label,
        "position": row.position or None,
        "player_id": row.player_id,
        "player_name": player.name if player else None,
        "team_id": row.team_id,
        "team": team_payload(team, league) if team else None,
        "formula_snapshot": row.formula_snapshot or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _formula_version(row: SeasonAward) -> int:
    snap = row.formula_snapshot if isinstance(row.formula_snapshot, dict) else {}
    try:
        return int(snap.get("formula_version") or 0)
    except (TypeError, ValueError):
        return 0


def _refresh_stale_award_rows(db: Session, rows: list[SeasonAward]) -> bool:
    """Recompute honor rolls saved before the current slot rules. Once per request."""
    seen: set[tuple] = db.info.setdefault("award_formula_refreshed", set())
    leagues: set[tuple[int, int]] = set()
    tournaments: set[int] = set()
    for row in rows:
        if _formula_version(row) == AWARD_FORMULA_VERSION:
            continue
        if row.tournament_id is not None:
            tournaments.add(int(row.tournament_id))
        elif row.league_id is not None:
            leagues.add((int(row.league_id), int(row.season)))
    changed = False
    for league_id, season in sorted(leagues):
        key = ("league", league_id, season)
        if key in seen:
            continue
        seen.add(key)
        publish_league_awards(db, league_id=league_id, season=season, announce=False)
        changed = True
    for tournament_id in sorted(tournaments):
        key = ("tournament", tournament_id)
        if key in seen:
            continue
        seen.add(key)
        publish_tournament_awards(db, tournament_id)
        changed = True
    if changed:
        db.info["pending_almanac_backfill"] = True
    return changed


def _load_award_rows(
    db: Session,
    statement,
    *,
    season_desc: bool = False,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    rows = list(db.scalars(statement).all())
    if refresh and _refresh_stale_award_rows(db, rows):
        rows = list(db.scalars(statement).all())
    return _hydrate_award_rows(db, rows, season_desc=season_desc)


def list_league_awards(db: Session, *, league_id: int, season: int) -> list[dict[str, Any]]:
    statement = select(SeasonAward).where(
        and_(
            SeasonAward.league_id == league_id,
            SeasonAward.season == season,
            SeasonAward.tournament_id.is_(None),
        )
    )
    return _load_award_rows(db, statement, refresh=True)


def list_season_awards(db: Session, *, season: int) -> list[dict[str, Any]]:
    """All published awards for one world season (league + tournament)."""
    return _load_award_rows(db, select(SeasonAward).where(SeasonAward.season == season), refresh=True)


def list_tournament_awards(db: Session, *, tournament_id: int) -> list[dict[str, Any]]:
    return _load_award_rows(
        db,
        select(SeasonAward).where(SeasonAward.tournament_id == tournament_id),
        refresh=True,
    )


def list_player_awards(db: Session, *, player_id: int) -> list[dict[str, Any]]:
    return _load_award_rows(
        db,
        select(SeasonAward).where(SeasonAward.player_id == player_id),
        season_desc=True,
    )


def list_team_awards(db: Session, *, team_id: int) -> list[dict[str, Any]]:
    """Awards won by players while on this franchise (SIM-244 history hook)."""
    return _load_award_rows(
        db,
        select(SeasonAward).where(SeasonAward.team_id == team_id),
        season_desc=True,
    )


def _hydrate_award_rows(
    db: Session,
    rows: list[SeasonAward],
    *,
    season_desc: bool = False,
) -> list[dict[str, Any]]:
    if not rows:
        return []
    rows = sorted(rows, key=lambda row: award_row_sort_key(row, season_desc=season_desc))
    player_ids = {row.player_id for row in rows}
    team_ids = {row.team_id for row in rows if row.team_id is not None}
    league_ids = {row.league_id for row in rows if row.league_id is not None}
    players = {
        row.id: row for row in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    }
    teams = {
        row.id: row for row in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    leagues = {
        row.id: row for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    return [
        award_payload(
            row,
            player=players.get(row.player_id),
            team=teams.get(row.team_id) if row.team_id else None,
            league=leagues.get(row.league_id) if row.league_id else None,
        )
        for row in rows
    ]


def _announce_league_awards(db: Session, *, league: League, season: int, awards: list[dict[str, Any]]) -> None:
    if not awards:
        return
    # One news wire per league award announcement (not one per trophy).
    names = ", ".join(
        f"{item['award_label']}: {item.get('player_name') or 'Unknown'}" for item in awards[:8]
    )
    if len(awards) > 8:
        names += f", +{len(awards) - 8} more"
    highlights = [
        {
            "type": "season_awards",
            "headline": f"{league.name} {season} awards announced",
            "detail": names,
            "team_id": awards[0].get("team_id"),
            "league_id": league.id,
            "season": season,
        }
    ]
    db.add(
        SimulationResult(
            season=season,
            result_type="season_awards",
            headline=f"{league.name} {season} awards announced",
            payload={"league_id": league.id, "awards": awards, "highlights": highlights, "message": names},
        )
    )


def publish_league_awards(db: Session, *, league_id: int, season: int, announce: bool = True) -> list[dict[str, Any]]:
    """Compute, persist, and optionally announce awards for one league season."""
    league = db.get(League, league_id)
    if league is None:
        return []
    candidates, min_pa, min_ip = _league_candidates(db, league_id=league_id, season=season)
    winners = _compute_award_winners(candidates, min_pa=min_pa, min_ip=min_ip)
    rows = _persist_winners(db, season=season, league_id=league_id, tournament_id=None, winners=winners)
    payloads = _hydrate_award_rows(db, rows)
    if announce:
        _announce_league_awards(db, league=league, season=season, awards=payloads)
    return payloads


def publish_league_awards_for_season(db: Session, season: int, *, announce: bool = True) -> list[int]:
    """Publish awards for every league that has archived standings that season."""
    league_ids = sorted(
        {
            row
            for row in db.scalars(
                select(TeamSeasonHistory.league_id).where(
                    and_(TeamSeasonHistory.season == season, TeamSeasonHistory.league_id.is_not(None))
                )
            ).all()
            if row is not None
        }
    )
    published: list[int] = []
    for league_id in league_ids:
        awards = publish_league_awards(db, league_id=league_id, season=season, announce=announce)
        if awards:
            published.append(league_id)
    return published


def publish_tournament_awards(db: Session, tournament_id: int) -> list[dict[str, Any]]:
    """Optional tournament honor roll from PlayerTournamentStats."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None or tournament.status != "complete":
        return []
    candidates, min_pa, min_ip = _tournament_candidates(db, tournament)
    winners = _compute_award_winners(candidates, min_pa=min_pa, min_ip=min_ip)
    rows = _persist_winners(
        db,
        season=tournament.season,
        league_id=tournament.league_id,
        tournament_id=tournament.id,
        winners=winners,
    )
    return _hydrate_award_rows(db, rows)
