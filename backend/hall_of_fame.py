"""
FILE GUIDE — Hall of Fame induction (SIM-240)
=============================================
Deterministic annual induction class from career totals + award points.
Eligible pool = retired players who have waited the configured years.
Rule text is returned by the API for commissioner visibility.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.awards import AWARD_TYPE_LABELS, list_player_awards
from backend.enums import SeasonAwardType, SimResultType
from backend.models import (
    HallOfFameInductee,
    Player,
    PlayerSeasonStats,
    SeasonAward,
    SimulationResult,
    Team,
)
from backend.retired_numbers import retire_on_hall_of_fame
from backend.serializers import team_payload

# Tunable induction rules (A1 + B1) — change without touching call sites.
HOF_CONFIG: dict[str, float | int] = {
    "wait_years": 5,
    "induction_interval": 1,
    "min_points": 80.0,
    "max_class_size": 5,
}

# Award contribution to HOF score (SIM-234 award types).
AWARD_POINTS: dict[str, float] = {
    SeasonAwardType.MVP: 25.0,
    SeasonAwardType.CY_YOUNG: 25.0,
    SeasonAwardType.ROTY: 10.0,
    SeasonAwardType.GOLD_GLOVE: 5.0,
    SeasonAwardType.SILVER_SLUGGER: 5.0,
}

# Career batting / pitching weights (documented + stored in formula_snapshot).
CAREER_WEIGHTS: dict[str, float] = {
    "hr": 0.5,
    "hits": 0.02,
    "rbi": 0.08,
    "sb": 0.1,
    "ops_plus_pa": 0.0004,  # sum(OPS+ × PA)
    "wins": 3.0,
    "so": 0.06,
    "sv": 1.5,
    "ip": 0.05,
    "era_plus_ip": 0.0008,  # sum(ERA+ × IP)
}

HOF_FORMULA_DOCS: dict[str, Any] = {
    "label": "Hall of Fame induction",
    "eligibility": (
        "Retired players only. Must wait wait_years seasons after retired_season "
        "before the class season (class_season − retired_season ≥ wait_years)."
    ),
    "schedule": (
        "One induction class every induction_interval seasons during offseason, "
        "after retirement processing."
    ),
    "score": (
        "Career batting: HR×0.5 + H×0.02 + RBI×0.08 + SB×0.1 + Σ(OPS+×PA)×0.0004. "
        "Career pitching: W×3.0 + SO×0.06 + SV×1.5 + IP×0.05 + Σ(ERA+×IP)×0.0008. "
        "Awards: MVP/Cy 25, ROTY 10, Gold Glove/Silver Slugger 5 each."
    ),
    "selection": (
        "Eligible players at or above min_points, ranked by points descending; "
        "top max_class_size inducted. Ties broken by player_id ascending."
    ),
    "config": dict(HOF_CONFIG),
    "award_points": dict(AWARD_POINTS),
    "career_weights": dict(CAREER_WEIGHTS),
}


def is_eligible(*, retired_season: int | None, class_season: int, wait_years: int | None = None) -> bool:
    """True when a retired career has waited long enough for this class season."""
    if retired_season is None:
        return False
    wait = int(wait_years if wait_years is not None else HOF_CONFIG["wait_years"])
    return int(class_season) - int(retired_season) >= wait


def _career_totals(rows: list[PlayerSeasonStats]) -> dict[str, float]:
    totals = {
        "games": 0.0,
        "pa": 0.0,
        "hits": 0.0,
        "hr": 0.0,
        "rbi": 0.0,
        "sb": 0.0,
        "ops_plus_pa": 0.0,
        "ip": 0.0,
        "wins": 0.0,
        "so": 0.0,
        "sv": 0.0,
        "era_plus_ip": 0.0,
        "seasons": float(len(rows)),
    }
    for row in rows:
        pa = float(row.pa or 0)
        ip = float(row.ip or 0)
        totals["games"] += float(row.games or 0)
        totals["pa"] += pa
        totals["hits"] += float(row.hits or 0)
        totals["hr"] += float(row.hr or 0)
        totals["rbi"] += float(row.rbi or 0)
        totals["sb"] += float(row.sb or 0)
        totals["ops_plus_pa"] += float(row.ops_plus or 0) * pa
        totals["ip"] += ip
        totals["wins"] += float(row.w or 0)
        totals["so"] += float(row.so or 0)
        totals["sv"] += float(row.sv or 0)
        totals["era_plus_ip"] += float(row.era_plus or 0) * ip
    return totals


def score_player(
    db: Session,
    player: Player,
    *,
    career_rows: list[PlayerSeasonStats] | None = None,
    award_rows: list[SeasonAward] | None = None,
) -> tuple[float, dict[str, Any]]:
    """
    Compute deterministic HOF points and a formula snapshot for one player.

    Snapshot stores career totals, award breakdown, and component contributions.
    """
    if career_rows is None:
        career_rows = list(
            db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.player_id == player.id)).all()
        )
    if award_rows is None:
        award_rows = list(
            db.scalars(select(SeasonAward).where(SeasonAward.player_id == player.id)).all()
        )

    totals = _career_totals(career_rows)
    batting = (
        totals["hr"] * CAREER_WEIGHTS["hr"]
        + totals["hits"] * CAREER_WEIGHTS["hits"]
        + totals["rbi"] * CAREER_WEIGHTS["rbi"]
        + totals["sb"] * CAREER_WEIGHTS["sb"]
        + totals["ops_plus_pa"] * CAREER_WEIGHTS["ops_plus_pa"]
    )
    pitching = (
        totals["wins"] * CAREER_WEIGHTS["wins"]
        + totals["so"] * CAREER_WEIGHTS["so"]
        + totals["sv"] * CAREER_WEIGHTS["sv"]
        + totals["ip"] * CAREER_WEIGHTS["ip"]
        + totals["era_plus_ip"] * CAREER_WEIGHTS["era_plus_ip"]
    )

    award_breakdown: dict[str, int] = {}
    award_points = 0.0
    for row in award_rows:
        key = row.award_type
        award_breakdown[key] = award_breakdown.get(key, 0) + 1
        award_points += float(AWARD_POINTS.get(key, 0.0))

    points = round(batting + pitching + award_points, 2)
    snapshot = {
        "career": {k: round(v, 2) for k, v in totals.items()},
        "components": {
            "batting": round(batting, 2),
            "pitching": round(pitching, 2),
            "awards": round(award_points, 2),
        },
        "award_counts": award_breakdown,
        "weights": dict(CAREER_WEIGHTS),
        "award_points_table": dict(AWARD_POINTS),
        "config": dict(HOF_CONFIG),
        "retired_season": player.retired_season,
        "position": player.position,
    }
    return points, snapshot


def _club_history(db: Session, player_id: int) -> list[dict[str, Any]]:
    """Unique clubs from career season stats, ordered by first appearance season."""
    rows = db.scalars(
        select(PlayerSeasonStats)
        .where(PlayerSeasonStats.player_id == player_id, PlayerSeasonStats.team_id.is_not(None))
        .order_by(PlayerSeasonStats.season, PlayerSeasonStats.id)
    ).all()
    seen: set[int] = set()
    clubs: list[dict[str, Any]] = []
    team_ids = {row.team_id for row in rows if row.team_id is not None}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    for row in rows:
        if row.team_id is None or row.team_id in seen:
            continue
        seen.add(row.team_id)
        team = teams.get(row.team_id)
        clubs.append(
            {
                "team_id": row.team_id,
                "season_first": row.season,
                "team": team_payload(team) if team else None,
                "name": f"{team.name} {team.nick_name}".strip() if team else f"Team {row.team_id}",
            }
        )
    return clubs


def inductee_payload(
    db: Session,
    row: HallOfFameInductee,
    *,
    player: Player | None = None,
    include_plaque: bool = True,
) -> dict[str, Any]:
    """Serialize one inductee for index / plaque / player page."""
    player = player or db.get(Player, row.player_id)
    payload: dict[str, Any] = {
        "id": row.id,
        "player_id": row.player_id,
        "player_name": player.name if player else None,
        "position": player.position if player else None,
        "class_season": row.class_season,
        "points": row.points,
        "retired_season": player.retired_season if player else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if include_plaque:
        career = (row.formula_snapshot or {}).get("career") or {}
        awards = list_player_awards(db, player_id=row.player_id)
        payload["plaque"] = {
            "career_line": {
                "seasons": int(career.get("seasons") or 0),
                "games": int(career.get("games") or 0),
                "hits": int(career.get("hits") or 0),
                "hr": int(career.get("hr") or 0),
                "rbi": int(career.get("rbi") or 0),
                "sb": int(career.get("sb") or 0),
                "wins": int(career.get("wins") or 0),
                "so": int(career.get("so") or 0),
                "sv": int(career.get("sv") or 0),
                "ip": round(float(career.get("ip") or 0), 1),
            },
            "clubs": _club_history(db, row.player_id),
            "awards": [
                {
                    "season": a.get("season"),
                    "award_type": a.get("award_type"),
                    "award_label": a.get("award_label")
                    or AWARD_TYPE_LABELS.get(a.get("award_type") or "", a.get("award_type")),
                    "position": a.get("position") or "",
                    "league_id": a.get("league_id"),
                    "tournament_id": a.get("tournament_id"),
                }
                for a in awards
            ],
            "formula_snapshot": row.formula_snapshot or {},
        }
    return payload


def get_inductee_for_player(db: Session, player_id: int) -> dict[str, Any] | None:
    """Return plaque payload for one player, or None if not inducted."""
    row = db.scalar(select(HallOfFameInductee).where(HallOfFameInductee.player_id == player_id))
    if row is None:
        return None
    return inductee_payload(db, row)


def list_hof_for_team(db: Session, team_id: int) -> list[dict[str, Any]]:
    """Inductees who logged at least one season with this franchise (SIM-244 hook)."""
    player_ids = set(
        db.scalars(
            select(PlayerSeasonStats.player_id).where(PlayerSeasonStats.team_id == team_id)
        ).all()
    )
    if not player_ids:
        return []
    rows = db.scalars(
        select(HallOfFameInductee)
        .where(HallOfFameInductee.player_id.in_(player_ids))
        .order_by(HallOfFameInductee.class_season.desc(), HallOfFameInductee.points.desc())
    ).all()
    return [
        inductee_payload(db, row, include_plaque=False)
        for row in rows
    ]


def list_hall_of_fame(db: Session) -> dict[str, Any]:
    """Full HOF index: rule docs + inductees grouped by class season."""
    rows = db.scalars(
        select(HallOfFameInductee).order_by(
            HallOfFameInductee.class_season.desc(),
            HallOfFameInductee.points.desc(),
            HallOfFameInductee.player_id,
        )
    ).all()
    player_ids = {row.player_id for row in rows}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}

    inductees = [
        inductee_payload(db, row, player=players.get(row.player_id), include_plaque=False)
        for row in rows
    ]
    classes: dict[int, list[dict[str, Any]]] = {}
    for item in inductees:
        classes.setdefault(int(item["class_season"]), []).append(item)

    return {
        "rule": HOF_FORMULA_DOCS,
        "count": len(inductees),
        "inductees": inductees,
        "classes": [
            {"class_season": season, "inductees": members}
            for season, members in sorted(classes.items(), reverse=True)
        ],
    }


def _should_run_class(class_season: int, *, config: dict[str, float | int] | None = None) -> bool:
    cfg = {**HOF_CONFIG, **(config or {})}
    interval = max(int(cfg["induction_interval"]), 1)
    return int(class_season) % interval == 0


def run_hall_of_fame_induction(
    db: Session,
    class_season: int,
    *,
    announce: bool = True,
    config: dict[str, float | int] | None = None,
) -> dict[str, Any]:
    """
    Run one HOF class for ``class_season`` (idempotent).

    Eligible retired careers meeting the wait + point threshold are ranked;
    up to max_class_size are persisted. Returns a summary for the offseason payload.
    """
    cfg = {**HOF_CONFIG, **(config or {})}
    wait_years = int(cfg["wait_years"])
    min_points = float(cfg["min_points"])
    max_class = int(cfg["max_class_size"])

    if not _should_run_class(class_season, config=cfg):
        return {
            "class_season": class_season,
            "skipped": True,
            "reason": "induction_interval",
            "inducted": [],
            "eligible_count": 0,
        }

    existing = db.scalars(
        select(HallOfFameInductee).where(HallOfFameInductee.class_season == class_season)
    ).all()
    if existing:
        return {
            "class_season": class_season,
            "skipped": True,
            "reason": "already_run",
            "inducted": [
                inductee_payload(db, row, include_plaque=False) for row in existing
            ],
            "eligible_count": len(existing),
        }

    already_in = set(db.scalars(select(HallOfFameInductee.player_id)).all())

    retired = db.scalars(
        select(Player).where(Player.retired_season.is_not(None)).order_by(Player.id)
    ).all()
    candidates: list[tuple[float, dict[str, Any], Player]] = []
    for player in retired:
        if player.id in already_in:
            continue
        if not is_eligible(
            retired_season=player.retired_season,
            class_season=class_season,
            wait_years=wait_years,
        ):
            continue
        points, snapshot = score_player(db, player)
        if points < min_points:
            continue
        candidates.append((points, snapshot, player))

    candidates.sort(key=lambda item: (-item[0], item[2].id))
    selected = candidates[:max_class]

    inducted_rows: list[HallOfFameInductee] = []
    for points, snapshot, player in selected:
        row = HallOfFameInductee(
            player_id=player.id,
            class_season=class_season,
            points=points,
            formula_snapshot=snapshot,
        )
        db.add(row)
        inducted_rows.append(row)
    db.flush()

    # SIM-308: same retirement as the commissioner action. Short tenure is refused
    # here and does not undo the induction. National teams are skipped.
    retirement_reports = [
        retire_on_hall_of_fame(db, player, season_retired=class_season)
        for _points, _snapshot, player in selected
    ]

    payloads = [inductee_payload(db, row, include_plaque=False) for row in inducted_rows]
    if announce and payloads:
        names = ", ".join(
            f"{item.get('player_name') or 'Unknown'} ({item['points']:.0f} pts)"
            for item in payloads[:8]
        )
        db.add(
            SimulationResult(
                season=class_season,
                result_type=SimResultType.HALL_OF_FAME,
                headline=f"Hall of Fame Class of {class_season}",
                payload={
                    "class_season": class_season,
                    "inductees": payloads,
                    "message": names,
                    "rule": HOF_FORMULA_DOCS,
                },
            )
        )
        db.flush()

    return {
        "class_season": class_season,
        "skipped": False,
        "inducted": payloads,
        "eligible_count": len(candidates),
        "min_points": min_points,
        "wait_years": wait_years,
        "retired_numbers": retirement_reports,
    }
