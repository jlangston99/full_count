"""
FILE GUIDE — Elo-style club power ratings
========================================
Club strength ratings separate from nation Elo.

What this file does:
    Maintains an Elo power rating for every club team. Ratings update after
    regular-season and club-tournament games finish. Ranks are global
    competition ranks (1-2-2-4) across all clubs.

Who calls it:
    Simulation after club games, standings serializers, the Club Rankings
    page, seed/rebuild, and optional tournament seeding by club power.

Formula (SIM-248):
    - Initial rating DEFAULT_ELO = 1500
    - expected = 1 / (1 + 10 ** ((opp - self) / 400))
    - delta = K * (score - expected) where score is 1 / 0 / 0.5
    - K from competition prestige via k_factor_for_prestige (~18 at 1, ~40 at 10);
      regular games use the clubs' league prestige (home league, else away);
      club tournament games use the tournament prestige; fallback K = 24
    - Ranks are global competition ranks (1-2-2-4) across all clubs
"""

from __future__ import annotations

from bisect import bisect_left, insort

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import ClubPowerRating, Game, League, Team, Tournament
from backend.prestige import k_factor_for_prestige
from backend.team_scope import is_club_team

DEFAULT_ELO = 1500.0
DEFAULT_K = 24.0

# Short UI / almanac footnote for the formula above.
POWER_RATING_FORMULA_NOTE = (
    "Club power: Elo from club results (start 1500). "
    "K scales with league/tournament prestige (~18–40). "
    "Ranks are global across all clubs; separate from nation Elo."
)


def expected_score(rating_a: float, rating_b: float) -> float:
    """Probability that side A beats side B based on Elo ratings."""
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def _competition_rankings(ordered_ratings: list[tuple[int, float]]) -> dict[int, int]:
    """Assign 1-2-2-4 style ranks to ratings already sorted highest first."""
    rankings: dict[int, int] = {}
    last_rating: float | None = None
    rank = 0
    for position, (team_id, rating) in enumerate(ordered_ratings, start=1):
        if last_rating is None or rating != last_rating:
            rank = position
            last_rating = rating
        rankings[team_id] = rank
    return rankings


def _get_or_create_rating(db: Session, team_id: int) -> ClubPowerRating:
    row = db.get(ClubPowerRating, team_id)
    if row is None:
        row = ClubPowerRating(team_id=team_id, rating=DEFAULT_ELO, games_played=0)
        db.add(row)
        db.flush()
    return row


def ensure_all_club_power_ratings(db: Session) -> None:
    """Create a default power rating row for every club team that lacks one."""
    team_ids = db.scalars(select(Team.id).where(Team.league_id.is_not(None))).all()
    for team_id in team_ids:
        _get_or_create_rating(db, team_id)


def k_factor_for_club_game(db: Session, game: Game, home: Team, away: Team) -> float:
    """K-factor from tournament prestige or the clubs' league prestige."""
    if game.game_type == "tournament" and game.tournament_id:
        tournament = db.get(Tournament, game.tournament_id)
        if tournament is not None:
            prestige = getattr(tournament, "prestige", None)
            if prestige is not None:
                return k_factor_for_prestige(prestige)
            return DEFAULT_K

    league_id = home.league_id or away.league_id or game.league_id
    if league_id is not None:
        league = db.get(League, league_id)
        if league is not None and getattr(league, "prestige", None) is not None:
            return k_factor_for_prestige(league.prestige)
    return DEFAULT_K


def apply_club_game_result(db: Session, game: Game) -> bool:
    """Update club power ratings when a club vs club game finishes."""
    if game.status != "final":
        return False
    if game.game_type not in {"regular", "tournament"}:
        return False

    home_team = db.get(Team, game.home_team_id)
    away_team = db.get(Team, game.away_team_id)
    if home_team is None or away_team is None:
        return False
    if not is_club_team(home_team) or not is_club_team(away_team):
        return False

    k_factor = k_factor_for_club_game(db, game, home_team, away_team)
    home_row = _get_or_create_rating(db, home_team.id)
    away_row = _get_or_create_rating(db, away_team.id)

    if game.home_score > game.away_score:
        home_score, away_score = 1.0, 0.0
    elif game.away_score > game.home_score:
        home_score, away_score = 0.0, 1.0
    else:
        home_score = away_score = 0.5

    home_expected = expected_score(home_row.rating, away_row.rating)
    away_expected = expected_score(away_row.rating, home_row.rating)

    home_row.rating += k_factor * (home_score - home_expected)
    away_row.rating += k_factor * (away_score - away_expected)
    home_row.games_played += 1
    away_row.games_played += 1
    return True


def rebuild_all_club_power_ratings(db: Session) -> None:
    """Reset and replay all finalized club regular/tournament games in order."""
    ensure_all_club_power_ratings(db)
    for row in db.scalars(select(ClubPowerRating)).all():
        row.rating = DEFAULT_ELO
        row.games_played = 0

    games = db.scalars(
        select(Game)
        .where(
            Game.status == "final",
            Game.game_type.in_(("regular", "tournament")),
        )
        .order_by(Game.date, Game.id)
    ).all()
    for game in games:
        apply_club_game_result(db, game)
    db.flush()


def _club_sort_key(team: Team) -> tuple[str, str, int]:
    """Tiebreak clubs exactly like ``rating_lookup`` after their Elo rating."""
    return (team.name, team.nick_name or "", team.id)


def historical_power_rank_extrema(db: Session, team_id: int) -> dict[str, dict[str, float | int] | None]:
    """Replay club Elo and return best/worst ranks with Elo at that rank.

    Rank 1 is best. For the best rank ever reached, report the highest Elo
    achieved while holding that rank. For the worst, report the lowest Elo
    achieved while holding that rank. Exact Elo ties use the same global
    competition ranks as ``rating_lookup``.
    """
    teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None))).all())
    club_ids = {team.id for team in teams}
    if team_id not in club_ids:
        return {"best": None, "worst": None}

    team_by_id = {team.id: team for team in teams}
    ratings = {club_id: DEFAULT_ELO for club_id in club_ids}
    order: list[tuple[float, str, str, int]] = []
    positions: dict[int, tuple[float, str, str, int]] = {}
    for club_id in club_ids:
        team = team_by_id[club_id]
        key = (-DEFAULT_ELO, *_club_sort_key(team))
        insort(order, key)
        positions[club_id] = key

    best_rank: int | None = None
    worst_rank: int | None = None
    best_elo: float | None = None
    worst_elo: float | None = None

    def snapshot() -> None:
        nonlocal best_rank, worst_rank, best_elo, worst_elo
        rank = bisect_left(order, (-ratings[team_id], "", "", -1)) + 1
        rating = ratings[team_id]
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best_elo = rating
        elif rank == best_rank:
            best_elo = max(best_elo if best_elo is not None else rating, rating)
        if worst_rank is None or rank > worst_rank:
            worst_rank = rank
            worst_elo = rating
        elif rank == worst_rank:
            worst_elo = min(worst_elo if worst_elo is not None else rating, rating)

    def update_rating(club_id: int, new_rating: float) -> None:
        old_key = positions[club_id]
        order.pop(bisect_left(order, old_key))
        ratings[club_id] = new_rating
        key = (-new_rating, *_club_sort_key(team_by_id[club_id]))
        insort(order, key)
        positions[club_id] = key

    def k_factor_for_game(game: Game, home: Team, away: Team) -> float:
        if game.game_type == "tournament" and game.tournament_id:
            prestige = tournament_prestige.get(game.tournament_id)
            return k_factor_for_prestige(prestige) if prestige is not None else DEFAULT_K
        league_id = home.league_id or away.league_id or game.league_id
        prestige = league_prestige.get(league_id) if league_id is not None else None
        return k_factor_for_prestige(prestige) if prestige is not None else DEFAULT_K

    league_prestige = {
        league.id: league.prestige for league in db.scalars(select(League)).all()
    }
    tournament_prestige = {
        tournament.id: tournament.prestige
        for tournament in db.scalars(select(Tournament)).all()
    }
    games = db.scalars(
        select(Game)
        .where(
            Game.status == "final",
            Game.game_type.in_(("regular", "tournament")),
        )
        .order_by(Game.date, Game.id)
    ).all()
    for game in games:
        home = team_by_id.get(game.home_team_id)
        away = team_by_id.get(game.away_team_id)
        if home is None or away is None:
            continue
        game_k = k_factor_for_game(game, home, away)
        home_rating = ratings[home.id]
        away_rating = ratings[away.id]
        if game.home_score > game.away_score:
            home_score, away_score = 1.0, 0.0
        elif game.away_score > game.home_score:
            home_score, away_score = 0.0, 1.0
        else:
            home_score = away_score = 0.5
        home_next = home_rating + game_k * (
            home_score - expected_score(home_rating, away_rating)
        )
        away_next = away_rating + game_k * (
            away_score - expected_score(away_rating, home_rating)
        )
        # Both sides of one game update from the same pre-game ratings,
        # matching apply_club_game_result's simultaneous Elo update.
        update_rating(home.id, home_next)
        update_rating(away.id, away_next)
        snapshot()

    if best_rank is None or worst_rank is None:
        current = rating_lookup(db).get(team_id)
        if current is None:
            return {"best": None, "worst": None}
        fallback = {
            "rank": int(current["power_rank"]),
            "rating": round(float(current["power_rating"]), 1),
        }
        return {"best": fallback, "worst": fallback}
    return {
        "best": {"rank": int(best_rank), "rating": round(float(best_elo or 0.0), 1)},
        "worst": {"rank": int(worst_rank), "rating": round(float(worst_elo or 0.0), 1)},
    }


def rating_lookup(
    db: Session,
    *,
    league_id: int | None = None,
) -> dict[int, dict[str, float | int]]:
    """
    Map team_id → {power_rating, power_rank, power_games}.

    power_rank is always a global competition rank across every club. When
    league_id is set, the map includes only that league's clubs, still with
    those global ranks.
    """
    ensure_all_club_power_ratings(db)

    rows = list(
        db.execute(
            select(ClubPowerRating, Team)
            .join(Team, Team.id == ClubPowerRating.team_id)
            .where(Team.league_id.is_not(None))
        ).all()
    )
    ordered = sorted(
        rows,
        key=lambda item: (-item[0].rating, item[1].name, item[1].nick_name or "", item[1].id),
    )
    rankings = _competition_rankings([(row.team_id, row.rating) for row, _team in ordered])

    lookup: dict[int, dict[str, float | int]] = {}
    for rating_row, team in ordered:
        if league_id is not None and team.league_id != league_id:
            continue
        lookup[rating_row.team_id] = {
            "power_rating": round(rating_row.rating, 1),
            "power_rank": rankings[rating_row.team_id],
            "power_games": rating_row.games_played,
        }
    return lookup


def rating_for_team(
    db: Session,
    team: Team | None,
    *,
    lookup: dict[int, dict[str, float | int]] | None = None,
) -> dict[str, float | int] | None:
    """Return power rating fields for one club team, or None for nationals."""
    if team is None or not is_club_team(team):
        return None
    ratings = lookup if lookup is not None else rating_lookup(db, league_id=team.league_id)
    return ratings.get(team.id)


def attach_power_ratings(
    db: Session,
    rows: list[dict],
    *,
    league_id: int | None = None,
) -> list[dict]:
    """Merge power_rating / power_rank / power_games onto standings-style rows."""
    if not rows:
        return rows
    team_ids = [row.get("id") for row in rows if row.get("id") is not None]
    if not team_ids:
        return rows
    resolved_league = league_id
    if resolved_league is None:
        league_ids = {row.get("league_id") for row in rows if row.get("league_id") is not None}
        if len(league_ids) == 1:
            resolved_league = next(iter(league_ids))
    lookup = rating_lookup(db, league_id=resolved_league)
    for row in rows:
        team_id = row.get("id")
        payload = lookup.get(team_id) if team_id is not None else None
        if payload:
            row.update(payload)
        else:
            row.setdefault("power_rating", None)
            row.setdefault("power_rank", None)
            row.setdefault("power_games", 0)
    return rows


def league_power_rankings(db: Session, league_id: int) -> list[dict]:
    """One league's clubs, ordered by their global power rank."""
    from backend.serializers import team_payload

    league = db.get(League, league_id)
    teams = db.scalars(select(Team).where(Team.league_id == league_id)).all()
    lookup = rating_lookup(db, league_id=league_id)
    rows: list[dict] = []
    for team in teams:
        power = lookup.get(team.id, {})
        rows.append(
            {
                **team_payload(team, league),
                "power_rating": power.get("power_rating", DEFAULT_ELO),
                "power_rank": power.get("power_rank"),
                "power_games": power.get("power_games", 0),
            }
        )
    rows.sort(key=lambda row: (row.get("power_rank") or 9999, row.get("name") or ""))
    return rows


def _league_filter_payload(league: League) -> dict:
    """Slim league row for the Club Rankings checkbox list and league column."""
    from backend.serializers import league_payload

    full = league_payload(league)
    return {
        "id": full["id"],
        "name": full["name"],
        "abbreviation": full["abbreviation"],
        "logo_path": full["logo_path"],
        "logo_paths": full["logo_paths"],
        "logo_missing": full["logo_missing"],
        "color_primary": full["color_primary"],
        "color_secondary": full["color_secondary"],
    }


def worldwide_club_power_rankings(db: Session) -> dict:
    """
    One worldwide club table ordered by global power rank.

    National teams are omitted. Rank is the same global competition rank
    standings shows as Pwr#; Power is the same Elo number.
    """
    from backend.serializers import team_payload

    leagues = list(db.scalars(select(League).order_by(League.name, League.id)).all())
    league_by_id = {league.id: league for league in leagues}
    lookup = rating_lookup(db)
    teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    clubs: list[dict] = []
    for team in teams:
        if not is_club_team(team):
            continue
        power = lookup.get(team.id)
        if power is None:
            continue
        league = league_by_id.get(team.league_id)
        clubs.append(
            {
                **team_payload(team, league),
                "power_rating": power["power_rating"],
                "power_rank": power["power_rank"],
                "power_games": power["power_games"],
            }
        )
    clubs.sort(key=lambda row: (row.get("power_rank") or 9999, row.get("name") or "", row.get("id") or 0))
    return {
        "formula_note": POWER_RATING_FORMULA_NOTE,
        "leagues": [_league_filter_payload(league) for league in leagues],
        "clubs": clubs,
    }
