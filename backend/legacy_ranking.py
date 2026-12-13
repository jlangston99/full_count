"""
FILE GUIDE — National Legacy Global Ranking
===========================================
Cumulative prestige-driven points for national teams from international
tournaments. Placement pots are the main source; win/loss flair is secondary.
Points never go below 0.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.models import Game, NationRating, Team, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.nation_ratings import nation_id_for_team
from backend.prestige import clamp_prestige, pot_for_prestige
from backend.team_scope import is_national_team


def _get_or_create_rating(db: Session, nation_id: int) -> NationRating:
    row = db.get(NationRating, nation_id)
    if row is None:
        row = NationRating(nation_id=nation_id, rating=1500.0, games_played=0, legacy_points=0)
        db.add(row)
        db.flush()
    if getattr(row, "legacy_points", None) is None:
        row.legacy_points = 0
    return row


def adjust_legacy_points(db: Session, nation_id: int, delta: int) -> int:
    """Apply a delta to legacy points, floored at 0. Returns new total."""
    row = _get_or_create_rating(db, nation_id)
    row.legacy_points = max(0, int(row.legacy_points or 0) + int(delta))
    return row.legacy_points


def split_placement_pot(pot: int, group_sizes: list[int]) -> list[list[int]]:
    """
    Split a prestige pot across placement groups.

    Group 0 (champion) gets half of remaining; group 1 gets half of remaining;
    … until the last group, which splits remaining evenly among its members.
    Within a multi-team group (except last uses even split of its share), split evenly.
    """
    if pot <= 0 or not group_sizes:
        return [[] for _ in group_sizes]

    remaining = int(pot)
    awards: list[list[int]] = []
    for index, size in enumerate(group_sizes):
        size = max(0, int(size))
        if size <= 0:
            awards.append([])
            continue
        is_last = index == len(group_sizes) - 1
        if is_last:
            share = remaining
        else:
            share = remaining // 2
            remaining -= share
        per = share // size if size else 0
        group_awards = [per] * size
        leftover = share - per * size
        if leftover and group_awards:
            group_awards[0] += leftover
        awards.append(group_awards)
    return awards


def final_stage_for_tournament(db: Session, tournament_id: int) -> TournamentStage | None:
    """Return the highest stage_number stage for a tournament."""
    cache = db.info.setdefault("sim545_final_stage", {})
    if tournament_id in cache:
        return cache[tournament_id]
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament_id)
        .order_by(TournamentStage.stage_number.desc())
        .limit(1)
    )
    cache[tournament_id] = stage
    return stage


def _last_round_played(db: Session, stage_id: int, team_id: int) -> int:
    """Highest tournament-game round number this team played in the stage."""
    max_round = db.scalar(
        select(func.max(TournamentGame.round_number)).where(
            and_(
                TournamentGame.stage_id == stage_id,
                (TournamentGame.home_team_id == team_id) | (TournamentGame.away_team_id == team_id),
            )
        )
    )
    return int(max_round or 0)


def placement_groups_for_final_stage(db: Session, tournament: Tournament) -> list[list[int]]:
    """
    Build ordered placement groups of team_ids for the final stage.

    Group 0: champion
    Group 1: runner-up (final opponent)
    Then groups of teams eliminated in the same last round (higher last-round first).
    """
    stage = final_stage_for_tournament(db, tournament.id)
    if stage is None:
        return []

    entries = db.scalars(
        select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
    ).all()
    if not entries:
        return []

    champion_id: int | None = None
    for entry in entries:
        if entry.status == "champion" and entry.team_id is not None:
            champion_id = entry.team_id
            break

    runner_up_id: int | None = None
    if champion_id is not None:
        max_round = db.scalar(
            select(func.max(TournamentGame.round_number)).where(TournamentGame.stage_id == stage.id)
        )
        if max_round is not None:
            final_games = db.scalars(
                select(TournamentGame).where(
                    and_(
                        TournamentGame.stage_id == stage.id,
                        TournamentGame.round_number == max_round,
                    )
                )
            ).all()
            for tg in final_games:
                game = db.get(Game, tg.game_id) if tg.game_id else None
                if game is None or game.status != "final":
                    continue
                if game.home_team_id == champion_id:
                    runner_up_id = game.away_team_id
                    break
                if game.away_team_id == champion_id:
                    runner_up_id = game.home_team_id
                    break

    by_last_round: dict[int, list[int]] = defaultdict(list)
    for entry in entries:
        if entry.team_id is None:
            continue
        if entry.team_id in {champion_id, runner_up_id}:
            continue
        last_round = _last_round_played(db, stage.id, entry.team_id)
        by_last_round[last_round].append(entry.team_id)

    groups: list[list[int]] = []
    if champion_id is not None:
        groups.append([champion_id])
    if runner_up_id is not None:
        groups.append([runner_up_id])
    for last_round in sorted(by_last_round.keys(), reverse=True):
        teams = sorted(by_last_round[last_round])
        if teams:
            groups.append(teams)
    return groups


def award_tournament_placement_pot(db: Session, tournament: Tournament) -> dict[int, int]:
    """
    Award prestige placement pot to national teams in the final stage.
    Idempotent via tournament.legacy_awarded. Returns nation_id -> points awarded.
    """
    if tournament.team_source != "national":
        return {}
    if getattr(tournament, "legacy_awarded", False):
        return {}

    groups = placement_groups_for_final_stage(db, tournament)
    if not groups:
        tournament.legacy_awarded = True
        return {}

    pot = pot_for_prestige(getattr(tournament, "prestige", None))
    sizes = [len(g) for g in groups]
    splits = split_placement_pot(pot, sizes)

    awarded: dict[int, int] = defaultdict(int)
    for team_ids, points_list in zip(groups, splits):
        for team_id, points in zip(team_ids, points_list):
            if points <= 0:
                continue
            team = db.get(Team, team_id)
            nation_id = nation_id_for_team(db, team)
            if nation_id is None:
                continue
            adjust_legacy_points(db, nation_id, points)
            awarded[nation_id] += points

    tournament.legacy_awarded = True
    return dict(awarded)


def apply_legacy_game_flair(db: Session, game: Game) -> bool:
    """
    Secondary win/loss flair after a national tournament game.
    +2 win (+3 in final stage), -1 loss, +1 per distinct round played this tournament.
    """
    if game.game_type != "tournament" or game.status != "final":
        return False
    if game.tournament_id is None:
        return False

    tournament = db.get(Tournament, game.tournament_id)
    if tournament is None or tournament.team_source != "national":
        return False

    home = db.get(Team, game.home_team_id)
    away = db.get(Team, game.away_team_id)
    if home is None or away is None:
        return False
    if not is_national_team(home) or not is_national_team(away):
        return False

    home_nation = nation_id_for_team(db, home)
    away_nation = nation_id_for_team(db, away)
    if home_nation is None or away_nation is None:
        return False

    tg = db.scalar(select(TournamentGame).where(TournamentGame.game_id == game.id))
    stage = db.get(TournamentStage, tg.stage_id) if tg is not None else None
    final_stage = final_stage_for_tournament(db, tournament.id)
    in_final_stage = (
        stage is not None
        and final_stage is not None
        and stage.id == final_stage.id
    )

    win_points = 3 if in_final_stage else 2
    if game.home_score > game.away_score:
        adjust_legacy_points(db, home_nation, win_points)
        adjust_legacy_points(db, away_nation, -1)
    elif game.away_score > game.home_score:
        adjust_legacy_points(db, away_nation, win_points)
        adjust_legacy_points(db, home_nation, -1)

    # +1 for each team's first appearance in this tournament round.
    if tg is not None:
        round_number = tg.round_number
        for team_id, nation_id in ((game.home_team_id, home_nation), (game.away_team_id, away_nation)):
            prior = db.scalar(
                select(func.count())
                .select_from(TournamentGame)
                .join(Game, Game.id == TournamentGame.game_id)
                .where(
                    and_(
                        TournamentGame.stage_id == tg.stage_id,
                        TournamentGame.round_number == round_number,
                        TournamentGame.game_id != game.id,
                        Game.status == "final",
                        (TournamentGame.home_team_id == team_id) | (TournamentGame.away_team_id == team_id),
                    )
                )
            )
            if not prior:
                adjust_legacy_points(db, nation_id, 1)

    return True


def recompute_legacy_from_history(db: Session) -> None:
    """Rebuild all national legacy points from completed tournament history."""
    ratings = db.scalars(select(NationRating)).all()
    for row in ratings:
        row.legacy_points = 0

    tournaments = db.scalars(select(Tournament).order_by(Tournament.season, Tournament.id)).all()
    for tournament in tournaments:
        tournament.legacy_awarded = False

    games = db.scalars(
        select(Game)
        .where(and_(Game.game_type == "tournament", Game.status == "final"))
        .order_by(Game.date, Game.id)
    ).all()
    for game in games:
        apply_legacy_game_flair(db, game)

    for tournament in tournaments:
        if tournament.status == "complete" and tournament.team_source == "national":
            award_tournament_placement_pot(db, tournament)

    db.flush()
