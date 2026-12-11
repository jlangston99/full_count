"""
FILE GUIDE — Elo-style national team ratings
==========================================
Elo-style national team ratings from international tournament results.

What this file does:
    Maintains a strength rating (like chess Elo) for each nation's baseball team.
    Ratings update after international tournament games; bigger events use a
    higher K-factor (faster rating change).

Who calls it:
    Simulation after tournament games, nation API endpoints, and team serializers.

Key concepts:
    - DEFAULT_ELO 1500: starting rating for every nation.
    - expected_score: probability of winning based on rating difference.
    - K-factor: how many rating points a win/loss is worth.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import season_phase_sort_index
from backend.models import Game, Nation, NationRating, NationSeasonSummary, Team, Tournament
from backend.prestige import k_factor_for_prestige
from backend.team_scope import is_national_team

DEFAULT_ELO = 1500.0


def expected_score(rating_a: float, rating_b: float) -> float:
    """Probability that side A beats side B based on Elo ratings."""
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def k_factor_for_tournament(tournament: Tournament | None) -> float:
    """How aggressively ratings should move for this tournament's importance."""
    if tournament is None:
        return 24.0
    prestige = getattr(tournament, "prestige", None)
    if prestige is not None:
        return k_factor_for_prestige(prestige)
    # Fallback for rows missing prestige (pre-migration).
    name = (tournament.name or "").lower()
    abbreviation = (tournament.abbreviation or "").upper()
    if "world cup" in name:
        return 40.0
    if "world baseball classic" in name or abbreviation == "WBC":
        return 36.0
    if tournament.type == "international" or tournament.team_source == "national":
        return 32.0
    return 24.0


def nation_id_for_team(db: Session, team: Team | None) -> int | None:
    """Map a national team shell to its Nation.id, or None for club teams."""
    if team is None or not is_national_team(team):
        return None
    nation = db.scalar(select(Nation).where(Nation.name == team.country))
    if nation is None:
        nation = db.scalar(select(Nation).where(Nation.name == team.name))
    return nation.id if nation is not None else None


def _get_or_create_rating(db: Session, nation_id: int) -> NationRating:
    row = db.get(NationRating, nation_id)
    if row is None:
        row = NationRating(nation_id=nation_id, rating=DEFAULT_ELO, games_played=0, legacy_points=0)
        db.add(row)
        db.flush()
    return row


def ensure_all_nation_ratings(db: Session) -> None:
    """Create a default rating row for every nation that lacks one."""
    nation_ids = db.scalars(select(Nation.id)).all()
    for nation_id in nation_ids:
        _get_or_create_rating(db, nation_id)


def apply_tournament_game_result(db: Session, game: Game) -> bool:
    """Update Elo ratings when a national tournament game finishes."""
    if game.game_type != "tournament" or game.status != "final":
        return False

    home_team = db.get(Team, game.home_team_id)
    away_team = db.get(Team, game.away_team_id)
    home_nation_id = nation_id_for_team(db, home_team)
    away_nation_id = nation_id_for_team(db, away_team)
    if home_nation_id is None or away_nation_id is None:
        return False

    tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
    k_factor = k_factor_for_tournament(tournament)

    home_row = _get_or_create_rating(db, home_nation_id)
    away_row = _get_or_create_rating(db, away_nation_id)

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


def rebuild_all_nation_ratings(db: Session) -> None:
    """Reset and replay all finalized tournament games in chronological order."""
    ensure_all_nation_ratings(db)
    for row in db.scalars(select(NationRating)).all():
        row.rating = DEFAULT_ELO
        row.games_played = 0

    games = db.scalars(
        select(Game)
        .where(Game.game_type == "tournament", Game.status == "final")
        .order_by(Game.date, Game.id)
    ).all()
    for game in games:
        apply_tournament_game_result(db, game)
    db.flush()


def _competition_rankings(ordered_ratings: list[tuple[int, float]]) -> dict[int, int]:
    """Assign 1-2-2-4 style ranks to ratings already sorted highest first."""
    rankings: dict[int, int] = {}
    last_rating: float | None = None
    rank = 0
    for position, (nation_id, rating) in enumerate(ordered_ratings, start=1):
        if last_rating is None or rating != last_rating:
            rank = position
            last_rating = rating
        rankings[nation_id] = rank
    return rankings


def rating_lookup(db: Session) -> dict[int, dict[str, float | int]]:
    rows = db.scalars(
        select(NationRating)
        .join(Nation, Nation.id == NationRating.nation_id)
        .order_by(NationRating.rating.desc(), Nation.name)
    ).all()
    rankings = _competition_rankings([(row.nation_id, row.rating) for row in rows])
    legacy_pairs = sorted(
        [(row.nation_id, float(row.legacy_points or 0)) for row in rows],
        key=lambda item: (-item[1], item[0]),
    )
    legacy_rankings = _competition_rankings(legacy_pairs)
    lookup: dict[int, dict[str, float | int]] = {}
    for rating_row in rows:
        lookup[rating_row.nation_id] = {
            "elo_rating": round(rating_row.rating, 1),
            "elo_rank": rankings[rating_row.nation_id],
            "elo_games": rating_row.games_played,
            "legacy_points": int(rating_row.legacy_points or 0),
            "legacy_rank": legacy_rankings[rating_row.nation_id],
        }
    return lookup


def rating_for_team(db: Session, team: Team | None, *, lookup: dict[int, dict[str, float | int]] | None = None) -> dict[str, float | int] | None:
    nation_id = nation_id_for_team(db, team)
    if nation_id is None:
        return None
    ratings = lookup if lookup is not None else rating_lookup(db)
    return ratings.get(nation_id)


def _lookup_from_rating_map(
    ratings: dict[int, float],
    *,
    games_played: dict[int, int] | None = None,
    legacy_points: dict[int, int] | None = None,
) -> dict[int, dict[str, float | int]]:
    """Build a rating_lookup-shaped dict from an in-memory Elo map."""
    rankings = _rankings_from_ratings(ratings)
    legacy = legacy_points or {}
    legacy_pairs = sorted(
        [(nation_id, float(legacy.get(nation_id, 0))) for nation_id in ratings],
        key=lambda item: (-item[1], item[0]),
    )
    legacy_rankings = _competition_rankings(legacy_pairs) if legacy else {}
    played = games_played or {}
    lookup: dict[int, dict[str, float | int]] = {}
    for nation_id, rating in ratings.items():
        row: dict[str, float | int] = {
            "elo_rating": round(rating, 1),
            "elo_rank": rankings[nation_id],
            "elo_games": played.get(nation_id, 0),
            "legacy_points": int(legacy.get(nation_id, 0)),
        }
        if legacy_rankings:
            row["legacy_rank"] = legacy_rankings[nation_id]
        lookup[nation_id] = row
    return lookup


def _replay_before_schedule_key(db: Session, target: tuple[int, int]) -> dict[int, dict[str, float | int]]:
    """Replay tournament games whose schedule position is strictly before ``target``."""
    from backend.sim.season_schedule import schedule_key_for_tournament

    nation_ids = list(db.scalars(select(Nation.id)).all())
    ratings = {row_id: DEFAULT_ELO for row_id in nation_ids}
    games_played = {row_id: 0 for row_id in nation_ids}
    legacy_rows = {
        row.nation_id: int(row.legacy_points or 0)
        for row in db.scalars(select(NationRating)).all()
    }
    games = db.scalars(
        select(Game)
        .where(Game.game_type == "tournament", Game.status == "final")
        .order_by(Game.date, Game.id)
    ).all()
    keyed: list[tuple[tuple[int, int], Game, Tournament]] = []
    for game in games:
        tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
        if tournament is None:
            continue
        key = schedule_key_for_tournament(db, tournament)
        if key is None:
            continue
        if key < target:
            keyed.append((key, game, tournament))
    keyed.sort(key=lambda item: (item[0], item[1].date or date.min, item[1].id))
    for _key, game, tournament in keyed:
        home_team = db.get(Team, game.home_team_id)
        away_team = db.get(Team, game.away_team_id)
        home_nation_id = nation_id_for_team(db, home_team)
        away_nation_id = nation_id_for_team(db, away_team)
        if home_nation_id is None or away_nation_id is None:
            continue
        k_factor = k_factor_for_tournament(tournament)
        if game.home_score > game.away_score:
            home_score, away_score = 1.0, 0.0
        elif game.away_score > game.home_score:
            home_score, away_score = 0.0, 1.0
        else:
            home_score = away_score = 0.5
        home_rating = ratings[home_nation_id]
        away_rating = ratings[away_nation_id]
        home_expected = expected_score(home_rating, away_rating)
        away_expected = expected_score(away_rating, home_rating)
        ratings[home_nation_id] = home_rating + k_factor * (home_score - home_expected)
        ratings[away_nation_id] = away_rating + k_factor * (away_score - away_expected)
        games_played[home_nation_id] += 1
        games_played[away_nation_id] += 1
    return _lookup_from_rating_map(ratings, games_played=games_played, legacy_points=legacy_rows)


def rating_lookup_at_event_start(db: Session, tournament: Tournament) -> dict[int, dict[str, float | int]]:
    """Official Elo locked when this event's schedule row starts."""
    from backend.sim.season_schedule import ensure_season_schedule, schedule_key_for_tournament

    if tournament.season is not None:
        ensure_season_schedule(db, int(tournament.season), bind=False)
    key = schedule_key_for_tournament(db, tournament)
    if key is None:
        return rating_lookup_at_phase_start(db, tournament.season, tournament.phase)
    return _replay_before_schedule_key(db, key)


def rating_lookup_at_phase_start(db: Session, season: int | None, phase: str | None) -> dict[int, dict[str, float | int]]:
    """Official rankings locked before a legacy phase, or before that phase's schedule row.

    Prefer schedule position when this season already has a year list. Falls back
    to the old phase sort when the list has not been built.
    """
    if season is not None and phase:
        from backend.sim.season_schedule import ensure_season_schedule, row_for_legacy_phase, schedule_rows

        ensure_season_schedule(db, int(season), bind=False)
        rows = schedule_rows(db, int(season))
        if rows:
            row = row_for_legacy_phase(db, int(season), phase, rows)
            if row is not None:
                return _replay_before_schedule_key(db, (int(season), int(row.schedule_index)))
    if season is None or not phase:
        return rating_lookup(db)

    nation_ids = list(db.scalars(select(Nation.id)).all())
    ratings = {row_id: DEFAULT_ELO for row_id in nation_ids}
    games_played = {row_id: 0 for row_id in nation_ids}
    legacy_rows = {
        row.nation_id: int(row.legacy_points or 0)
        for row in db.scalars(select(NationRating)).all()
    }

    games = db.scalars(
        select(Game)
        .where(Game.game_type == "tournament", Game.status == "final")
        .order_by(Game.date, Game.id)
    ).all()
    games_by_phase: dict[tuple[int, str], list[tuple[Game, Tournament | None]]] = {}
    for game in games:
        tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
        if tournament is None or not tournament.phase:
            continue
        games_by_phase.setdefault((game.season, tournament.phase), []).append((game, tournament))

    target_key = (season, season_phase_sort_index(phase), phase)
    phase_keys = sorted(
        games_by_phase,
        key=lambda key: (key[0], season_phase_sort_index(key[1]), key[1]),
    )
    for phase_season, phase_name in phase_keys:
        phase_key = (phase_season, season_phase_sort_index(phase_name), phase_name)
        if phase_key >= target_key:
            break
        for game, tournament in games_by_phase[(phase_season, phase_name)]:
            home_team = db.get(Team, game.home_team_id)
            away_team = db.get(Team, game.away_team_id)
            home_nation_id = nation_id_for_team(db, home_team)
            away_nation_id = nation_id_for_team(db, away_team)
            if home_nation_id is None or away_nation_id is None:
                continue

            k_factor = k_factor_for_tournament(tournament)
            if game.home_score > game.away_score:
                home_score, away_score = 1.0, 0.0
            elif game.away_score > game.home_score:
                home_score, away_score = 0.0, 1.0
            else:
                home_score = away_score = 0.5

            home_rating = ratings[home_nation_id]
            away_rating = ratings[away_nation_id]
            home_expected = expected_score(home_rating, away_rating)
            away_expected = expected_score(away_rating, home_rating)
            ratings[home_nation_id] = home_rating + k_factor * (home_score - home_expected)
            ratings[away_nation_id] = away_rating + k_factor * (away_score - away_expected)
            games_played[home_nation_id] += 1
            games_played[away_nation_id] += 1

    return _lookup_from_rating_map(ratings, games_played=games_played, legacy_points=legacy_rows)


def apply_official_elo_snapshot(
    entry,
    rating: dict[str, float | int] | None,
) -> None:
    """Persist phase-start Elo onto a tournament entry when a rating is available."""
    if not rating:
        return
    rank = rating.get("elo_rank")
    elo = rating.get("elo_rating")
    if rank is not None:
        entry.elo_rank = int(rank)
    if elo is not None:
        entry.elo_rating = float(elo)


def copy_official_elo_snapshot(source_entry, target_entry) -> bool:
    """Copy locked Elo fields from an earlier entry; return True if both present."""
    if source_entry is None or source_entry.elo_rank is None or source_entry.elo_rating is None:
        return False
    target_entry.elo_rank = source_entry.elo_rank
    target_entry.elo_rating = source_entry.elo_rating
    return True


def official_rating_payload(
    *,
    entry=None,
    live: dict[str, float | int] | None = None,
    official: dict[str, float | int] | None = None,
) -> dict[str, float | int]:
    """Entry display payload: locked phase-start rank, live Elo rating.

    Rank: entry snapshot → official phase-start lookup (never live mid-event rank).
    Rating: live Nation Elo first; entry/official snapshot only as fallback.
    Legacy points / elo_games still come from live when available.
    """
    payload: dict[str, float | int] = {}
    locked_rank = getattr(entry, "elo_rank", None) if entry is not None else None
    locked_rating = getattr(entry, "elo_rating", None) if entry is not None else None

    if locked_rank is not None:
        payload["elo_rank"] = int(locked_rank)
    elif official and official.get("elo_rank") is not None:
        payload["elo_rank"] = int(official["elo_rank"])

    if live and live.get("elo_rating") is not None:
        payload["elo_rating"] = float(live["elo_rating"])
    elif locked_rating is not None:
        payload["elo_rating"] = float(locked_rating)
    elif official and official.get("elo_rating") is not None:
        payload["elo_rating"] = float(official["elo_rating"])

    source = live or official
    if source:
        if "elo_games" in source:
            payload["elo_games"] = source["elo_games"]
        if "legacy_points" in source:
            payload["legacy_points"] = source["legacy_points"]
        if "legacy_rank" in source:
            payload["legacy_rank"] = source["legacy_rank"]
    return payload


def _rankings_from_ratings(ratings: dict[int, float]) -> dict[int, int]:
    ordered = sorted(ratings.items(), key=lambda item: (-item[1], item[0]))
    return _competition_rankings(ordered)


def backfill_tournament_entry_official_elo(db: Session) -> int:
    """Stamp phase-start Elo onto national entries missing rank and/or rating."""
    from backend.models import Tournament, TournamentEntry

    tournaments = db.scalars(select(Tournament).where(Tournament.team_source == "national")).all()
    cache: dict[tuple[int | None, str | None], dict[int, dict[str, float | int]]] = {}
    updated = 0
    for tournament in tournaments:
        entries = db.scalars(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id == tournament.id,
                (TournamentEntry.elo_rank.is_(None) | TournamentEntry.elo_rating.is_(None)),
            )
        ).all()
        if not entries:
            continue
        key = (tournament.season, tournament.id)
        if key not in cache:
            cache[key] = rating_lookup_at_event_start(db, tournament)
        lookup = cache[key]
        for entry in entries:
            team = db.get(Team, entry.team_id)
            before_rank = entry.elo_rank
            before_rating = entry.elo_rating
            apply_official_elo_snapshot(entry, rating_for_team(db, team, lookup=lookup))
            if entry.elo_rank != before_rank or entry.elo_rating != before_rating:
                updated += 1
    if updated:
        db.flush()
    return updated


def _rank_points_after_initial_intl_phase(rank_points: list[dict]) -> list[dict]:
    """Return snapshots strictly after the first season's opening event.

    New points carry schedule_index. Older points still use the intl_phase_i boundary.
    """
    if not rank_points:
        return []
    first_season = min(
        (point["season"] for point in rank_points if point.get("season") is not None),
        default=None,
    )
    if first_season is None:
        return []
    opening_indexes = [
        int(point["schedule_index"])
        for point in rank_points
        if point.get("season") == first_season and point.get("schedule_index") is not None
    ]
    opening_index = min(opening_indexes) if opening_indexes else None
    intl_phase_i_index = season_phase_sort_index("intl_phase_i")
    kept = []
    for point in rank_points:
        season = point.get("season", first_season)
        if season > first_season:
            kept.append(point)
            continue
        if season < first_season:
            continue
        if point.get("schedule_index") is not None and opening_index is not None:
            if int(point["schedule_index"]) > opening_index:
                kept.append(point)
            continue
        if season_phase_sort_index(point.get("phase")) > intl_phase_i_index:
            kept.append(point)
    return kept


def _history_summary(
    *,
    elo_points: list[dict],
    rank_points: list[dict],
    current_lookup: dict[int, dict[str, float | int]],
    nation_id: int,
) -> dict:
    current = current_lookup.get(nation_id, {})
    if not elo_points and not rank_points:
        return {
            "current_rating": current.get("elo_rating"),
            "current_rank": current.get("elo_rank"),
            "min_rating": current.get("elo_rating"),
            "max_rating": current.get("elo_rating"),
            "best_rank": None,
            "worst_rank": None,
            "average_rating": current.get("elo_rating"),
            "average_rank": current.get("elo_rank"),
        }

    elo_values = [point["elo_rating"] for point in elo_points]
    rank_values = [point["elo_rank"] for point in rank_points if point.get("elo_rank") is not None]
    # Yearly offseason series (SIM-451): every archived season counts for best/worst.
    # Legacy phase snapshots still skip the opening intl_phase_i boundary.
    if rank_points and all((point.get("phase") or "") == "offseason" for point in rank_points):
        extreme_source = rank_points
    else:
        extreme_source = _rank_points_after_initial_intl_phase(rank_points)
    extreme_rank_values = [
        point["elo_rank"] for point in extreme_source if point.get("elo_rank") is not None
    ]
    return {
        "current_rating": elo_points[-1]["elo_rating"] if elo_points else current.get("elo_rating"),
        "current_rank": rank_points[-1]["elo_rank"] if rank_points else current.get("elo_rank"),
        "min_rating": min(elo_values) if elo_values else current.get("elo_rating"),
        "max_rating": max(elo_values) if elo_values else current.get("elo_rating"),
        "best_rank": min(extreme_rank_values) if extreme_rank_values else None,
        "worst_rank": max(extreme_rank_values) if extreme_rank_values else None,
        "average_rating": round(sum(elo_values) / len(elo_values), 1) if elo_values else current.get("elo_rating"),
        "average_rank": round(sum(rank_values) / len(rank_values), 1) if rank_values else current.get("elo_rank"),
    }


def nation_elo_history(db: Session, nation_id: int) -> dict:
    """Replay tournament games chronologically and return Elo history for one nation."""
    return all_nation_elo_histories(db).get(
        nation_id,
        {
            "elo_points": [],
            "rank_points": [],
            "summary": {},
            "scale": {"elo_min": None, "elo_max": None, "rank_min": None, "rank_max": None},
        },
    )


def _yearly_offseason_rank_points(
    db: Session,
    *,
    nation_ids: list[int],
    current_lookup: dict[int, dict[str, float | int]],
) -> dict[int, list[dict[str, int | float | str]]]:
    """One Global Rank point per archived season from NationSeasonSummary (+ live tip)."""
    from backend.team_records import resolve_season

    rank_points_by_nation: dict[int, list[dict[str, int | float | str]]] = {
        row_id: [] for row_id in nation_ids
    }
    summaries = db.scalars(
        select(NationSeasonSummary).order_by(NationSeasonSummary.season, NationSeasonSummary.nation_id)
    ).all()
    seasons_seen: list[int] = []
    season_index: dict[int, int] = {}
    for row in summaries:
        season = int(row.season)
        if season not in season_index:
            season_index[season] = len(season_index) + 1
            seasons_seen.append(season)
        payload = row.payload if isinstance(row.payload, dict) else {}
        ratings = payload.get("ratings") if isinstance(payload.get("ratings"), dict) else {}
        elo_rank = ratings.get("elo_rank")
        if elo_rank is None or row.nation_id not in rank_points_by_nation:
            continue
        rank_points_by_nation[row.nation_id].append(
            {
                "phase_index": season_index[season],
                "season": season,
                "phase": "offseason",
                "elo_rank": int(elo_rank),
            }
        )

    # Live tip for the in-progress season when no (or stale) year-end summary exists yet.
    try:
        current_season = int(resolve_season(db))
    except Exception:
        current_season = None
    if current_season is not None:
        if current_season not in season_index:
            season_index[current_season] = len(season_index) + 1
        tip_index = season_index[current_season]
        for nation_id in nation_ids:
            live = current_lookup.get(nation_id) or {}
            live_rank = live.get("elo_rank")
            if live_rank is None:
                continue
            series = rank_points_by_nation[nation_id]
            if series and series[-1].get("season") == current_season:
                series[-1] = {
                    "phase_index": tip_index,
                    "season": current_season,
                    "phase": "offseason",
                    "elo_rank": int(live_rank),
                }
            else:
                series.append(
                    {
                        "phase_index": tip_index,
                        "season": current_season,
                        "phase": "offseason",
                        "elo_rank": int(live_rank),
                    }
                )
    return rank_points_by_nation


def all_nation_elo_histories(db: Session) -> dict[int, dict]:
    """Replay tournament games for Elo; Global Rank uses yearly offseason summaries (SIM-451)."""
    nation_ids = list(db.scalars(select(Nation.id)).all())
    ratings = {row_id: DEFAULT_ELO for row_id in nation_ids}
    elo_points_by_nation: dict[int, list[dict[str, int | float | str]]] = {row_id: [] for row_id in nation_ids}
    team_game_numbers = {row_id: 0 for row_id in nation_ids}

    games = db.scalars(
        select(Game)
        .where(Game.game_type == "tournament", Game.status == "final")
        .order_by(Game.date, Game.id)
    ).all()

    games_by_phase: dict[tuple[int, str], list[tuple[Game, Tournament | None]]] = {}
    for game in games:
        tournament = db.get(Tournament, game.tournament_id) if game.tournament_id else None
        if tournament is None or not tournament.phase:
            continue
        games_by_phase.setdefault((game.season, tournament.phase), []).append((game, tournament))

    phase_keys = sorted(
        games_by_phase,
        key=lambda key: (key[0], season_phase_sort_index(key[1]), key[1]),
    )
    for season, phase in phase_keys:
        for game, tournament in games_by_phase[(season, phase)]:
            home_team = db.get(Team, game.home_team_id)
            away_team = db.get(Team, game.away_team_id)
            home_nation_id = nation_id_for_team(db, home_team)
            away_nation_id = nation_id_for_team(db, away_team)
            if home_nation_id is None or away_nation_id is None:
                continue

            k_factor = k_factor_for_tournament(tournament)

            if game.home_score > game.away_score:
                home_score, away_score = 1.0, 0.0
            elif game.away_score > game.home_score:
                home_score, away_score = 0.0, 1.0
            else:
                home_score = away_score = 0.5

            home_rating = ratings[home_nation_id]
            away_rating = ratings[away_nation_id]
            home_expected = expected_score(home_rating, away_rating)
            away_expected = expected_score(away_rating, home_rating)
            ratings[home_nation_id] = home_rating + k_factor * (home_score - home_expected)
            ratings[away_nation_id] = away_rating + k_factor * (away_score - away_expected)

            for nation_id in (home_nation_id, away_nation_id):
                team_game_numbers[nation_id] += 1
                team_game_number = team_game_numbers[nation_id]
                elo_points_by_nation[nation_id].append(
                    {
                        "team_game_number": team_game_number,
                        # Backward compatibility for existing API consumers.
                        "game_number": team_game_number,
                        "elo_rating": round(ratings[nation_id], 1),
                    }
                )

    histories: dict[int, dict] = {}
    current_lookup = rating_lookup(db)
    rank_points_by_nation = _yearly_offseason_rank_points(
        db, nation_ids=nation_ids, current_lookup=current_lookup
    )

    all_elo_values = [
        point["elo_rating"]
        for points in elo_points_by_nation.values()
        for point in points
        if point.get("elo_rating") is not None
    ]
    all_rank_values = [
        point["elo_rank"]
        for points in rank_points_by_nation.values()
        for point in points
        if point.get("elo_rank") is not None
    ]
    # Shared Y domains so every nation's Elo/rank chart uses the same scale.
    global_scale = {
        "elo_min": min(all_elo_values) if all_elo_values else None,
        "elo_max": max(all_elo_values) if all_elo_values else None,
        "rank_min": min(all_rank_values) if all_rank_values else None,
        "rank_max": max(all_rank_values) if all_rank_values else None,
    }

    for nation_id in nation_ids:
        elo_points = elo_points_by_nation[nation_id]
        rank_points = rank_points_by_nation[nation_id]
        histories[nation_id] = {
            "elo_points": elo_points,
            "rank_points": rank_points,
            "points": elo_points,
            "scale": global_scale,
            "summary": _history_summary(
                elo_points=elo_points,
                rank_points=rank_points,
                current_lookup=current_lookup,
                nation_id=nation_id,
            ),
        }
    return histories


def phase_elo_extremes(db: Session) -> dict[str, dict | None]:
    """Top and bottom nations by current Elo rank."""
    ratings = rating_lookup(db)
    ranked = [
        (nation_id, data)
        for nation_id, data in ratings.items()
        if data.get("elo_games", 0) > 0 and data.get("elo_rank") is not None
    ]
    if not ranked:
        return {"top": None, "bottom": None}
    ranked.sort(key=lambda item: item[1]["elo_rank"])
    top_id, top_data = ranked[0]
    bottom_id, bottom_data = ranked[-1]
    top_nation = db.get(Nation, top_id)
    bottom_nation = db.get(Nation, bottom_id)
    return {
        "top": {
            "nation_id": top_id,
            "name": top_nation.name if top_nation else None,
            "elo_rank": top_data["elo_rank"],
            "elo_rating": top_data["elo_rating"],
        },
        "bottom": {
            "nation_id": bottom_id,
            "name": bottom_nation.name if bottom_nation else None,
            "elo_rank": bottom_data["elo_rank"],
            "elo_rating": bottom_data["elo_rating"],
        },
    }
