"""
FILE GUIDE — Player tournament stats
====================================
Accumulate and rebuild per-player stats for tournament games (club playoffs,
GAC, and national competitions like the WBC / World Cup).

Who calls it:
  - sim/engine.py — bind live counting to PlayerTournamentStats during tournament sims
  - database.init_db — one-time backfill from existing tournament box scores
  - routers/players.py, routers/teams.py — read paths for player/team profiles
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.models import BoxScoreLinePlayer, Game, PlayerTournamentStats, Tournament
from backend.stats_metrics import recompute_batting_rates, recompute_pitching_rates


def ensure_tournament_stat_rows(
    db: Session,
    *,
    tournament_id: int,
    season: int,
    player_team: dict[int, int],
) -> dict[int, PlayerTournamentStats]:
    """Load or create PlayerTournamentStats rows for the given players in one tournament."""
    player_ids = list(player_team.keys())
    if not player_ids:
        return {}

    existing = {
        row.player_id: row
        for row in db.scalars(
            select(PlayerTournamentStats).where(
                PlayerTournamentStats.tournament_id == tournament_id,
                PlayerTournamentStats.player_id.in_(player_ids),
            )
        ).all()
    }
    for player_id, team_id in player_team.items():
        row = existing.get(player_id)
        if row is None:
            row = PlayerTournamentStats(
                player_id=player_id,
                tournament_id=tournament_id,
                season=season,
                team_id=team_id,
            )
            db.add(row)
            existing[player_id] = row
        elif row.team_id is None and team_id is not None:
            row.team_id = team_id
    db.flush()
    return existing


def rebuild_player_tournament_stats(db: Session, *, tournament_id: int | None = None) -> int:
    """
    Rebuild PlayerTournamentStats from final tournament box scores.

    When tournament_id is set, only that tournament is rebuilt; otherwise all
    tournaments with final games are rebuilt. Returns the number of rows written.
    """
    game_filter = [
        Game.status == "final",
        Game.tournament_id.isnot(None),
    ]
    if tournament_id is not None:
        game_filter.append(Game.tournament_id == tournament_id)
        db.execute(delete(PlayerTournamentStats).where(PlayerTournamentStats.tournament_id == tournament_id))
    else:
        # Full rebuild — clear existing rows first.
        db.execute(delete(PlayerTournamentStats))
    db.flush()

    lines = list(
        db.execute(
            select(BoxScoreLinePlayer, Game)
            .join(Game, Game.id == BoxScoreLinePlayer.game_id)
            .where(*game_filter)
        ).all()
    )
    if not lines:
        return 0

    # (tournament_id, player_id) -> aggregated counting bag + team_id + season + game ids
    bags: dict[tuple[int, int], dict] = {}
    games_played: dict[tuple[int, int], set[int]] = defaultdict(set)

    for line, game in lines:
        if game.tournament_id is None:
            continue
        key = (game.tournament_id, line.player_id)
        bag = bags.get(key)
        if bag is None:
            bag = {
                "season": game.season,
                "team_id": line.team_id,
                "ab": 0,
                "hits": 0,
                "doubles": 0,
                "triples": 0,
                "hr": 0,
                "runs": 0,
                "rbi": 0,
                "bb": 0,
                "so": 0,
                "sb": 0,
                "cs": 0,
                "hbp": 0,
                "sf": 0,
                "gdp": 0,
                "ph": 0,
                "pr": 0,
                "ip": 0.0,
                "h": 0,
                "er": 0,
                "runs_allowed": 0,
                "hr_allowed": 0,
                "gs": 0,
                "w": 0,
                "l": 0,
                "sv": 0,
                "hld": 0,
                "bs": 0,
                "cg": 0,
                "sho": 0,
                "qs": 0,
                "gf": 0,
                "irs": 0,
            }
            bags[key] = bag
        games_played[key].add(line.game_id)
        if line.team_id is not None:
            bag["team_id"] = line.team_id
        if line.is_pitcher:
            bag["ip"] = round(bag["ip"] + float(line.ip or 0), 1)
            bag["h"] += int(line.h or 0)
            bag["er"] += int(line.er or 0)
            bag["bb"] += int(line.bb or 0)
            bag["so"] += int(line.so or 0)
            bag["runs_allowed"] += int(line.r or 0)
            bag["hr_allowed"] += int(line.hr_allowed or 0)
            bag["gs"] += int(line.gs or 0)
            bag["w"] += int(getattr(line, "w", 0) or 0)
            bag["l"] += int(getattr(line, "l", 0) or 0)
            bag["sv"] += int(getattr(line, "sv", 0) or 0)
            bag["hld"] += int(getattr(line, "hld", 0) or 0)
            bag["bs"] += int(getattr(line, "bs", 0) or 0)
            bag["cg"] += int(getattr(line, "cg", 0) or 0)
            bag["sho"] += int(getattr(line, "sho", 0) or 0)
            bag["qs"] += int(getattr(line, "qs", 0) or 0)
            bag["gf"] += int(getattr(line, "gf", 0) or 0)
            bag["irs"] += int(getattr(line, "irs", 0) or 0)
        else:
            bag["ab"] += int(line.ab or 0)
            bag["hits"] += int(line.h or 0)
            bag["doubles"] += int(line.doubles or 0)
            bag["triples"] += int(line.triples or 0)
            bag["hr"] += int(line.hr or 0)
            bag["runs"] += int(line.r or 0)
            bag["rbi"] += int(line.rbi or 0)
            bag["bb"] += int(line.bb or 0)
            bag["so"] += int(line.so or 0)
            bag["sb"] += int(line.sb or 0)
            bag["cs"] += int(getattr(line, "cs", 0) or 0)
            bag["hbp"] += int(getattr(line, "hbp", 0) or 0)
            bag["sf"] += int(getattr(line, "sf", 0) or 0)
            bag["gdp"] += int(getattr(line, "gdp", 0) or 0)
            bag["ph"] += int(getattr(line, "ph", 0) or 0)
            bag["pr"] += int(getattr(line, "pr", 0) or 0)

    rows: list[PlayerTournamentStats] = []
    for (tid, player_id), bag in bags.items():
        row = PlayerTournamentStats(
            player_id=player_id,
            tournament_id=tid,
            season=bag["season"],
            team_id=bag["team_id"],
            games=len(games_played[(tid, player_id)]),
            ab=bag["ab"],
            hits=bag["hits"],
            doubles=bag["doubles"],
            triples=bag["triples"],
            hr=bag["hr"],
            runs=bag["runs"],
            rbi=bag["rbi"],
            bb=bag["bb"],
            so=bag["so"],
            sb=bag["sb"],
            cs=bag["cs"],
            hbp=bag["hbp"],
            sf=bag["sf"],
            gdp=bag["gdp"],
            ph=bag["ph"],
            pr=bag["pr"],
            ip=bag["ip"],
            h=bag["h"],
            er=bag["er"],
            runs_allowed=bag["runs_allowed"],
            hr_allowed=bag["hr_allowed"],
            gs=bag["gs"],
            w=bag["w"],
            l=bag["l"],
            sv=bag["sv"],
            hld=bag["hld"],
            bs=bag["bs"],
            cg=bag["cg"],
            sho=bag["sho"],
            qs=bag["qs"],
            gf=bag["gf"],
            irs=bag["irs"],
        )
        recompute_batting_rates(row)
        recompute_pitching_rates(row)
        rows.append(row)

    db.add_all(rows)
    db.flush()
    return len(rows)


def backfill_player_tournament_stats_if_empty(db: Session) -> int:
    """Populate PlayerTournamentStats once when the table has no rows yet."""
    existing = db.scalar(select(func.count()).select_from(PlayerTournamentStats)) or 0
    if existing > 0:
        return 0
    has_tournament_games = db.scalar(
        select(func.count())
        .select_from(Game)
        .where(Game.status == "final", Game.tournament_id.isnot(None))
    )
    if not has_tournament_games:
        return 0
    return rebuild_player_tournament_stats(db)


def tournament_stats_payload(stats: PlayerTournamentStats, tournament: Tournament | None = None) -> dict:
    """Serialize one player tournament stats row for API responses."""
    return {
        "player_id": stats.player_id,
        "season": stats.season,
        "tournament_id": stats.tournament_id,
        "tournament_name": tournament.name if tournament else None,
        "tournament_abbreviation": tournament.abbreviation if tournament else None,
        "team_source": tournament.team_source if tournament else None,
        "team_id": stats.team_id,
        "games": stats.games,
        "pa": stats.pa,
        "ab": stats.ab,
        "hits": stats.hits,
        "doubles": stats.doubles,
        "triples": stats.triples,
        "hr": stats.hr,
        "runs": stats.runs,
        "rbi": stats.rbi,
        "bb": stats.bb,
        "so": stats.so,
        "sb": stats.sb,
        "cs": stats.cs,
        "hbp": getattr(stats, "hbp", 0) or 0,
        "sf": getattr(stats, "sf", 0) or 0,
        "gdp": getattr(stats, "gdp", 0) or 0,
        "errors": getattr(stats, "errors", 0) or 0,
        "putouts": None if getattr(stats, "putouts", None) is None else int(stats.putouts),
        "assists": None if getattr(stats, "assists", None) is None else int(stats.assists),
        "double_plays": None if getattr(stats, "double_plays", None) is None else int(stats.double_plays),
        "ph": getattr(stats, "ph", 0) or 0,
        "pr": getattr(stats, "pr", 0) or 0,
        "avg": stats.avg,
        "obp": stats.obp,
        "slg": stats.slg,
        "ops": stats.ops,
        "ops_plus": stats.ops_plus,
        "gs": stats.gs,
        "ip": stats.ip,
        "w": stats.w or 0,
        "l": stats.l or 0,
        "sv": stats.sv or 0,
        "hld": getattr(stats, "hld", 0) or 0,
        "bs": getattr(stats, "bs", 0) or 0,
        "cg": getattr(stats, "cg", 0) or 0,
        "sho": getattr(stats, "sho", 0) or 0,
        "qs": getattr(stats, "qs", 0) or 0,
        "gf": getattr(stats, "gf", 0) or 0,
        "irs": getattr(stats, "irs", 0) or 0,
        "era": stats.era,
        "whip": stats.whip,
        "h": stats.h,
        "er": stats.er,
        "runs_allowed": stats.runs_allowed,
        "hr_allowed": stats.hr_allowed,
        "era_plus": stats.era_plus,
    }
