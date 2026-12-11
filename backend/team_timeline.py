"""
FILE GUIDE — season timeline series for a team (SIM-343)
========================================================
Builds season-by-season chart series for Team Detail:

  - league: games back from the archived league leader
  - playoffs / gac / tournaments: placement rank (1 = champion at the top)
  - xii: Big XII / WBL conference tier played that year (national teams only)

Who calls it:
  GET /api/teams/{id}/timeline
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
from backend.serializers import team_card_payload
from backend.team_profile import _placement_label, _tournament_category
from backend.tournament_history import placement_rank
from backend.wbl import FAMILY_KEY, conference_name


def _games_back(wins: int, losses: int, leader_wins: int, leader_losses: int) -> float:
    return round(((leader_wins - wins) + (losses - leader_losses)) / 2, 1)


def _leader_row(peers: list[TeamSeasonHistory]) -> TeamSeasonHistory | None:
    if not peers:
        return None
    standing = [row for row in peers if row.final_standing == 1]
    if standing:
        return standing[0]
    return max(peers, key=lambda row: (row.wins - row.losses, row.wins, -row.losses))


def _league_points(db: Session, team_id: int) -> list[dict]:
    from backend.sim_clock import EPOCH_YEAR

    history = db.scalars(
        select(TeamSeasonHistory)
        .where(
            TeamSeasonHistory.team_id == team_id,
            TeamSeasonHistory.season >= EPOCH_YEAR,
        )
        .order_by(TeamSeasonHistory.season.asc())
    ).all()
    if not history:
        return []

    seasons = {row.season for row in history}
    league_ids = {row.league_id for row in history if row.league_id is not None}
    peers_by_key: dict[tuple[int, int], list[TeamSeasonHistory]] = defaultdict(list)
    if seasons and league_ids:
        peer_rows = db.scalars(
            select(TeamSeasonHistory).where(
                and_(
                    TeamSeasonHistory.season.in_(seasons),
                    TeamSeasonHistory.league_id.in_(league_ids),
                )
            )
        ).all()
        for row in peer_rows:
            if row.league_id is None:
                continue
            peers_by_key[(row.season, row.league_id)].append(row)

    points: list[dict] = []
    for row in history:
        if row.league_id is None:
            continue
        peers = peers_by_key.get((row.season, row.league_id), [row])
        leader = _leader_row(peers)
        if leader is None:
            continue
        value = _games_back(row.wins, row.losses, leader.wins, leader.losses)
        if row.final_standing == 1:
            finish = "Champion"
        elif row.final_standing:
            finish = f"#{row.final_standing}"
        else:
            finish = "—"
        points.append(
            {
                "season": row.season,
                "value": value,
                "label": f"{finish} · {value:g} GB",
                "wins": row.wins,
                "losses": row.losses,
                "final_standing": row.final_standing,
                "league_id": row.league_id,
            }
        )
    return points


def _best_tournament_entries(db: Session, team_id: int) -> list[tuple[TournamentEntry, Tournament, TournamentStage]]:
    rows = db.execute(
        select(TournamentEntry, Tournament, TournamentStage)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .join(Tournament, Tournament.id == TournamentEntry.tournament_id)
        .where(TournamentEntry.team_id == team_id)
        .order_by(Tournament.season.asc(), Tournament.id.asc())
    ).all()

    def _priority(row) -> tuple[int, int]:
        entry, _, stage = row
        return (stage.stage_number or 0, 1 if entry.status == "champion" else 0)

    best_by_tournament: dict[int, tuple] = {}
    for row in rows:
        tournament = row[1]
        current = best_by_tournament.get(tournament.id)
        if current is None or _priority(row) > _priority(current):
            best_by_tournament[tournament.id] = row
    return [row for row in rows if best_by_tournament.get(row[1].id) is row]


def _placement_series(
    db: Session,
    team_id: int,
    *,
    categories: set[str] | None = None,
    exclude_wbl: bool = True,
) -> list[dict]:
    points: list[dict] = []
    for entry, tournament, stage in _best_tournament_entries(db, team_id):
        is_wbl = (tournament.family_key or "") == FAMILY_KEY or (tournament.type or "") == "wbl"
        if exclude_wbl and is_wbl:
            continue
        category = _tournament_category(tournament)
        if categories is not None and category not in categories:
            continue
        placement = _placement_label(
            db, team_id=team_id, tournament=tournament, entry=entry, stage=stage
        )
        rank = placement_rank(placement)
        if rank is None:
            continue
        points.append(
            {
                "season": tournament.season,
                "value": rank,
                "label": placement,
                "tournament_id": tournament.id,
                "tournament_name": tournament.name,
                "category": category,
            }
        )
    # One point per season: keep the best (lowest) placement when multiple events fire.
    by_season: dict[int, dict] = {}
    for point in points:
        existing = by_season.get(point["season"])
        if existing is None or point["value"] < existing["value"]:
            by_season[point["season"]] = point
    return [by_season[season] for season in sorted(by_season)]


def _xii_points(db: Session, team_id: int) -> list[dict]:
    from backend.team_scope import is_national_team

    team = db.get(Team, team_id)
    if team is None or not is_national_team(team):
        return []

    rows = db.execute(
        select(Tournament, TournamentEntry)
        .join(TournamentEntry, TournamentEntry.tournament_id == Tournament.id)
        .where(
            TournamentEntry.team_id == team_id,
            Tournament.family_key == FAMILY_KEY,
        )
        .order_by(Tournament.season.asc(), Tournament.family_tier.asc())
    ).all()

    by_season: dict[int, dict] = {}
    for tournament, _entry in rows:
        tier = int(tournament.family_tier or 0)
        if tier < 1:
            continue
        # Prefer the lowest (best) tier if a team somehow appears twice.
        existing = by_season.get(tournament.season)
        if existing is None or tier < existing["value"]:
            by_season[tournament.season] = {
                "season": tournament.season,
                "value": tier,
                "label": conference_name(tier),
                "tournament_id": tournament.id,
                "tournament_name": tournament.name,
                "tier": tier,
            }
    return [by_season[season] for season in sorted(by_season)]


def _mode(
    *,
    key: str,
    label: str,
    y_label: str,
    y_metric: str,
    higher_is_better: bool,
    points: list[dict],
    y_min: float | None = None,
    y_max: float | None = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "y_label": y_label,
        "y_metric": y_metric,
        "higher_is_better": higher_is_better,
        "y_min": y_min,
        "y_max": y_max,
        "points": points,
    }


def build_team_timeline(db: Session, team_id: int) -> dict | None:
    """Return chart modes for one team, or None if the team does not exist."""
    team = db.get(Team, team_id)
    if team is None:
        return None

    from backend.team_scope import is_national_team

    national = is_national_team(team)
    league = _league_points(db, team_id)
    playoffs = _placement_series(db, team_id, categories={"league_playoffs"})
    gac = _placement_series(db, team_id, categories={"gac"})
    tournaments = _placement_series(
        db,
        team_id,
        categories={"preseason", "regional", "world_cup", "wbc", "other"},
    )

    modes = [
        _mode(
            key="league",
            label="League",
            y_label="Games back",
            y_metric="games_back",
            higher_is_better=False,
            points=league,
            y_min=0,
        ),
        _mode(
            key="playoffs",
            label="Playoffs",
            y_label="Placement",
            y_metric="placement",
            higher_is_better=False,
            points=playoffs,
            y_min=1,
        ),
        _mode(
            key="gac",
            label="GAC",
            y_label="Placement",
            y_metric="placement",
            higher_is_better=False,
            points=gac,
            y_min=1,
        ),
        _mode(
            key="tournaments",
            label="Tournaments",
            y_label="Placement",
            y_metric="placement",
            higher_is_better=False,
            points=tournaments,
            y_min=1,
        ),
    ]
    # Clubs never play Big XII — omit the mode entirely (SIM-429).
    if national:
        modes.append(
            _mode(
                key="xii",
                label="XII",
                y_label="Table tier",
                y_metric="tier",
                higher_is_better=False,
                points=_xii_points(db, team_id),
                y_min=1,
                y_max=13,
            )
        )

    if national:
        default_mode = next(
            (mode["key"] for mode in modes if mode["key"] in {"xii", "tournaments", "gac", "playoffs"} and mode["points"]),
            next((mode["key"] for mode in modes if mode["points"]), "tournaments"),
        )
    else:
        default_mode = next((mode["key"] for mode in modes if mode["points"]), "league")

    team_card = team_card_payload(team)
    # Normalize to multi-series shape so the chart can render logos + overlays.
    for mode in modes:
        mode["series"] = (
            [{"team_id": team_id, "team": team_card, "points": mode["points"]}]
            if mode["points"]
            else []
        )

    return {
        "team_id": team_id,
        "team": team_card,
        "teams": [team_card],
        "is_national": national,
        "default_mode": default_mode,
        "modes": modes,
    }
