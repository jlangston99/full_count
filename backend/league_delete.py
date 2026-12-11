"""
FILE GUIDE — Delete a league (SIM-323)
======================================
What this file does:
    Offseason delete of one league. Default (keep franchises) wipes the
    competition and leaves clubs unaffiliated with their players. Optional
    dissolve also removes those clubs and sends active pros to free agency.

Who calls it:
    ``DELETE /api/leagues/{id}`` and ``GET /api/leagues/{id}/delete-preview``.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.league_edit_guards import get_current_phase, is_offseason
from backend.models import (
    BerthRecipe,
    BoxScoreLinePlayer,
    ClubPowerRating,
    CurrentSeasonState,
    FranchiseEvent,
    Game,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSeasonAlmanac,
    LeagueSubLeague,
    Player,
    PlayerMilestone,
    PlayerSeasonStats,
    PlayerSplitStats,
    PlayerTournamentStats,
    QualifierSpot,
    RecordBookEntry,
    RecordBreakEvent,
    RelegationPlayoff,
    RelegationRule,
    RetiredNumber,
    RivalPair,
    SeasonAward,
    SeasonSchedule,
    Team,
    TeamBallparkHistory,
    TeamBallparkSlot,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentBallparkSlot,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    TransactionLog,
    YouthRosterSlot,
)

LAST_LEAGUE_DETAIL = (
    "Cannot delete the last remaining league. The year still has to have a league."
)


class LeagueDeleteRejected(Exception):
    """Offseason or last-league refusal. The router maps this to HTTP 409."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def deletion_block_reason(db: Session, league_count: int) -> str | None:
    """Why this world cannot delete a league, or None when delete is allowed."""
    reasons: list[str] = []
    if league_count <= 1:
        reasons.append(LAST_LEAGUE_DETAIL)
    if not is_offseason(db):
        phase = get_current_phase(db) or "unknown"
        reasons.append(
            "Leagues can only be deleted during the offseason "
            f"(current phase: {phase}). "
            "Mid-season delete is not allowed — advance into offseason first."
        )
    if not reasons:
        return None
    return " ".join(reasons)


def league_delete_preview(db: Session, league_id: int) -> dict:
    """Counts and lock state for the confirm dialog. Does not delete anything."""
    league = db.get(League, league_id)
    if league is None:
        raise LookupError("League not found.")
    league_count = _league_count(db)
    tournament_ids = _tournament_ids(db, league_id)
    team_count = int(
        db.scalar(select(func.count()).select_from(Team).where(Team.league_id == league_id)) or 0
    )
    reason = deletion_block_reason(db, league_count)
    return {
        "id": league.id,
        "name": league.name,
        "team_count": team_count,
        "game_count": len(_competition_game_ids(db, league_id, tournament_ids)),
        "playoff_count": len(tournament_ids),
        "is_offseason": is_offseason(db),
        "is_last_league": league_count <= 1,
        "can_delete": reason is None,
        "blocked_reason": reason,
        "default_mode": "keep_franchises",
    }


def delete_league(db: Session, league_id: int, *, dissolve_clubs: bool = False) -> dict:
    """
    Remove one league.

    ``dissolve_clubs`` False (default) keeps franchises and players on those clubs.
    True also deletes the clubs and sends active pros to free agency.
    """
    league = db.get(League, league_id)
    if league is None:
        raise LookupError("League not found.")

    league_count = _league_count(db)
    reason = deletion_block_reason(db, league_count)
    if reason is not None:
        raise LeagueDeleteRejected(reason)

    name = league.name
    team_ids = list(db.scalars(select(Team.id).where(Team.league_id == league_id)).all())
    division_ids = list(db.scalars(select(LeagueDivision.id).where(LeagueDivision.league_id == league_id)).all())
    subleague_ids = list(
        db.scalars(select(LeagueSubLeague.id).where(LeagueSubLeague.league_id == league_id)).all()
    )
    tournament_ids = _tournament_ids(db, league_id)

    _wipe_competition(db, league_id=league_id, tournament_ids=tournament_ids)

    if dissolve_clubs:
        _dissolve_clubs(db, team_ids)
    else:
        _unaffiliate_clubs(db, team_ids)

    _null_structure_pointers(db, league_id, division_ids, subleague_ids)
    for chunk in _chunks(division_ids):
        db.query(LeagueDivision).filter(LeagueDivision.id.in_(chunk)).delete(synchronize_session=False)
    for chunk in _chunks(subleague_ids):
        db.query(LeagueSubLeague).filter(LeagueSubLeague.id.in_(chunk)).delete(synchronize_session=False)
    db.query(LeagueScheduleConfig).filter(LeagueScheduleConfig.league_id == league_id).delete(
        synchronize_session=False
    )
    db.flush()
    # Drop stale identity-map rows so cascade does not try to delete structure twice.
    db.expunge_all()
    league = db.get(League, league_id)
    if league is not None:
        db.delete(league)
    db.flush()
    return {
        "success": True,
        "deleted_id": league_id,
        "name": name,
        "dissolve_clubs": bool(dissolve_clubs),
        "team_count": len(team_ids),
        "playoff_count": len(tournament_ids),
    }


def _league_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(League)) or 0)


def _tournament_ids(db: Session, league_id: int) -> list[int]:
    return list(db.scalars(select(Tournament.id).where(Tournament.league_id == league_id)).all())


def _chunks(values, size: int = 400):
    items = [int(value) for value in values if value is not None]
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _delete_in(db: Session, model, column, ids) -> None:
    for chunk in _chunks(ids):
        db.query(model).filter(column.in_(chunk)).delete(synchronize_session=False)


def _null_in(db: Session, model, column, ids) -> None:
    for chunk in _chunks(ids):
        db.query(model).filter(column.in_(chunk)).update({column: None}, synchronize_session=False)


def _delete_any(db: Session, model, columns, ids) -> None:
    for chunk in _chunks(ids):
        db.query(model).filter(or_(*[column.in_(chunk) for column in columns])).delete(synchronize_session=False)


def _competition_game_ids(db: Session, league_id: int, tournament_ids: list[int]) -> set[int]:
    ids: set[int] = set(db.scalars(select(Game.id).where(Game.league_id == league_id)).all())
    for chunk in _chunks(tournament_ids):
        ids.update(db.scalars(select(Game.id).where(Game.tournament_id.in_(chunk))).all())
        ids.update(
            db.scalars(
                select(TournamentGame.game_id)
                .join(TournamentStage, TournamentGame.stage_id == TournamentStage.id)
                .where(TournamentStage.tournament_id.in_(chunk))
            ).all()
        )
    return ids


def _detach_games(db: Session, game_ids: set[int]) -> None:
    """Keep career milestones; drop game links that would block the purge."""
    _null_in(db, PlayerMilestone, PlayerMilestone.game_id, game_ids)


def _purge_games(db: Session, game_ids: set[int]) -> None:
    if not game_ids:
        return
    from backend.creation import purge_games

    _detach_games(db, game_ids)
    for chunk in _chunks(game_ids):
        purge_games(db, chunk)


def _drop_schedule_rows(db: Session, tournament_ids: list[int]) -> None:
    if not tournament_ids:
        return
    rows = list(
        db.scalars(select(SeasonSchedule).where(SeasonSchedule.tournament_id.in_(tournament_ids))).all()
    )
    if not rows:
        return
    doomed = {row.id for row in rows}
    state = db.get(CurrentSeasonState, 1)
    needs_rebind = state is not None and state.current_schedule_id in doomed
    if needs_rebind and state is not None:
        state.current_schedule_id = None
    for row in rows:
        db.delete(row)
    db.flush()
    if needs_rebind and state is not None:
        from backend.sim.season_schedule import bind_pointer

        bind_pointer(db, state)


def _wipe_competition(
    db: Session,
    *,
    league_id: int,
    tournament_ids: list[int],
) -> None:
    """Remove structure-adjacent competition rows. Clubs are handled by the caller."""
    game_ids = _competition_game_ids(db, league_id, tournament_ids)
    _drop_schedule_rows(db, tournament_ids)
    for chunk in _chunks(tournament_ids):
        db.query(Player).filter(Player.nt_duty_tournament_id.in_(chunk)).update(
            {
                Player.nt_duty_tournament_id: None,
                Player.nt_duty_nation_id: None,
                Player.nt_duty_status: None,
            },
            synchronize_session=False,
        )

    _delete_in(db, TournamentBallparkSlot, TournamentBallparkSlot.tournament_id, tournament_ids)
    _delete_in(db, TournamentAlmanac, TournamentAlmanac.tournament_id, tournament_ids)
    _delete_in(db, PlayerTournamentStats, PlayerTournamentStats.tournament_id, tournament_ids)
    _delete_in(db, SeasonAward, SeasonAward.tournament_id, tournament_ids)

    rule_ids = _rule_ids(db, league_id)
    _delete_in(db, RelegationPlayoff, RelegationPlayoff.rule_id, rule_ids)
    _delete_in(db, RelegationPlayoff, RelegationPlayoff.tournament_id, tournament_ids)
    _delete_in(db, RelegationRule, RelegationRule.id, rule_ids)
    _null_in(db, RelegationRule, RelegationRule.tournament_id, tournament_ids)

    recipe_ids = list(
        db.scalars(select(BerthRecipe.id).where(BerthRecipe.source_league_id == league_id)).all()
    )
    db.query(QualifierSpot).filter(QualifierSpot.source_league_id == league_id).delete(synchronize_session=False)
    _delete_in(db, QualifierSpot, QualifierSpot.recipe_id, recipe_ids)
    _delete_in(db, BerthRecipe, BerthRecipe.id, recipe_ids)

    db.query(LeagueSeasonAlmanac).filter(LeagueSeasonAlmanac.league_id == league_id).delete(
        synchronize_session=False
    )
    db.query(SeasonAward).filter(SeasonAward.league_id == league_id).delete(synchronize_session=False)
    db.query(RecordBookEntry).filter(RecordBookEntry.league_id == league_id).delete(synchronize_session=False)
    db.query(RecordBreakEvent).filter(RecordBreakEvent.league_id == league_id).delete(synchronize_session=False)

    db.query(PlayerMilestone).filter(PlayerMilestone.league_id == league_id).update(
        {PlayerMilestone.league_id: None},
        synchronize_session=False,
    )
    db.query(TeamSeasonHistory).filter(TeamSeasonHistory.league_id == league_id).update(
        {TeamSeasonHistory.league_id: None},
        synchronize_session=False,
    )

    _purge_games(db, game_ids)

    from backend.creation import delete_tournament

    for tournament_id in tournament_ids:
        try:
            delete_tournament(db, int(tournament_id))
        except LookupError:
            continue
    db.flush()


def _rule_ids(db: Session, league_id: int) -> list[int]:
    """Promo/rel rules that start or end in this league."""
    return list(
        db.scalars(
            select(RelegationRule.id).where(
                or_(
                    RelegationRule.from_league_id == league_id,
                    RelegationRule.to_league_id == league_id,
                )
            )
        ).all()
    )


def _unaffiliate_clubs(db: Session, team_ids: list[int]) -> None:
    """Leave franchises in the world with no league, subleague, or division."""
    for chunk in _chunks(team_ids):
        db.query(Team).filter(Team.id.in_(chunk)).update(
            {Team.league_id: None, Team.subleague_id: None, Team.division_id: None},
            synchronize_session=False,
        )


def _dissolve_clubs(db: Session, team_ids: list[int]) -> None:
    """Delete clubs that were in the league and send active pros to free agency."""
    if not team_ids:
        return
    from backend.sim.free_agency import AMATEUR, FREE_AGENT, RETIRED

    players: list[Player] = []
    for chunk in _chunks(team_ids):
        players.extend(db.scalars(select(Player).where(Player.team_id.in_(chunk))).all())
    for player in players:
        player.team_id = None
        if not player.is_active or player.player_status in {AMATEUR, RETIRED}:
            continue
        player.player_status = FREE_AGENT
        player.is_active = True
    db.flush()

    _null_in(db, PlayerSeasonStats, PlayerSeasonStats.team_id, team_ids)
    _null_in(db, PlayerTournamentStats, PlayerTournamentStats.team_id, team_ids)
    _null_in(db, PlayerSplitStats, PlayerSplitStats.team_id, team_ids)
    _null_in(db, SeasonAward, SeasonAward.team_id, team_ids)
    _null_in(db, PlayerMilestone, PlayerMilestone.team_id, team_ids)
    _null_in(db, RecordBookEntry, RecordBookEntry.team_id, team_ids)
    _null_in(db, RecordBreakEvent, RecordBreakEvent.team_id, team_ids)
    _null_in(db, QualifierSpot, QualifierSpot.assigned_team_id, team_ids)
    _null_in(db, TransactionLog, TransactionLog.team_id, team_ids)
    _null_in(db, FranchiseEvent, FranchiseEvent.team_id, team_ids)
    _null_in(db, League, League.current_leader_team_id, team_ids)
    _null_in(db, Team, Team.parent_team_id, team_ids)

    extra_games: set[int] = set()
    for chunk in _chunks(team_ids):
        extra_games.update(
            db.scalars(
                select(Game.id).where(or_(Game.home_team_id.in_(chunk), Game.away_team_id.in_(chunk)))
            ).all()
        )
    _purge_games(db, extra_games)
    _delete_any(db, TournamentGame, [TournamentGame.home_team_id, TournamentGame.away_team_id], team_ids)
    _delete_in(db, BoxScoreLinePlayer, BoxScoreLinePlayer.team_id, team_ids)
    _delete_any(
        db,
        RelegationPlayoff,
        [RelegationPlayoff.home_team_id, RelegationPlayoff.away_team_id, RelegationPlayoff.winner_team_id],
        team_ids,
    )
    _delete_in(db, TournamentEntry, TournamentEntry.team_id, team_ids)
    _delete_in(db, YouthRosterSlot, YouthRosterSlot.team_id, team_ids)
    _delete_in(db, TeamSeasonHistory, TeamSeasonHistory.team_id, team_ids)
    _delete_in(db, TeamBallparkHistory, TeamBallparkHistory.team_id, team_ids)
    _delete_in(db, TeamBallparkSlot, TeamBallparkSlot.team_id, team_ids)
    _delete_in(db, ClubPowerRating, ClubPowerRating.team_id, team_ids)
    _delete_in(db, RetiredNumber, RetiredNumber.franchise_id, team_ids)
    _delete_any(db, RivalPair, [RivalPair.team_low_id, RivalPair.team_high_id], team_ids)
    _delete_in(db, Team, Team.id, team_ids)
    db.flush()


def _null_structure_pointers(
    db: Session,
    league_id: int,
    division_ids: list[int],
    subleague_ids: list[int],
) -> None:
    """Clear leftover FKs so subleagues and divisions can leave with the league."""
    db.query(Team).filter(Team.league_id == league_id).update(
        {Team.league_id: None, Team.subleague_id: None, Team.division_id: None},
        synchronize_session=False,
    )
    db.query(TeamSeasonHistory).filter(TeamSeasonHistory.league_id == league_id).update(
        {TeamSeasonHistory.league_id: None},
        synchronize_session=False,
    )
    for chunk in _chunks(division_ids):
        db.query(Team).filter(Team.division_id.in_(chunk)).update(
            {Team.division_id: None},
            synchronize_session=False,
        )
        db.query(TeamSeasonHistory).filter(TeamSeasonHistory.division_id.in_(chunk)).update(
            {TeamSeasonHistory.division_id: None},
            synchronize_session=False,
        )
        db.query(RelegationRule).filter(RelegationRule.from_division_id.in_(chunk)).update(
            {RelegationRule.from_division_id: None},
            synchronize_session=False,
        )
        db.query(RelegationRule).filter(RelegationRule.to_division_id.in_(chunk)).update(
            {RelegationRule.to_division_id: None},
            synchronize_session=False,
        )
    for chunk in _chunks(subleague_ids):
        db.query(Team).filter(Team.subleague_id.in_(chunk)).update(
            {Team.subleague_id: None},
            synchronize_session=False,
        )
