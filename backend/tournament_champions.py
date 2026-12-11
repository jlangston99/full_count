"""Resolve overall tournament champions from final-stage entries.

Intermediate multi-elim stages (e.g. World Cup Playoff Brackets / Euro Brackets)
mark each independent-bracket winner as ``champion``. Those must not override the
final-stage tournament champion when computing titles / winner summaries.

SIM-446: when the final stage is a completed pool and never wrote status=champion,
derive the title from pool standings — never promote an earlier-stage bracket
"champion" (e.g. Estonia in Euro 2001) as the overall winner.
"""

from __future__ import annotations

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.models import (
    Game,
    Team,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)

_POOL_LIKE_FORMATS = frozenset({"pool_play", "round_robin", "swiss", "swiss_pool_race"})


def is_pool_like_stage(stage: TournamentStage | None) -> bool:
    """True when standings (not bracket finals) decide places on this stage."""
    if stage is None:
        return False
    return (stage.format or "").lower() in _POOL_LIKE_FORMATS


def tournament_final_stage(db: Session, tournament_id: int | None) -> TournamentStage | None:
    """Highest non-zero stage for a tournament (the podium / title stage)."""
    if tournament_id is None:
        return None
    for stage in db.scalars(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament_id)
        .order_by(TournamentStage.stage_number.desc())
    ).all():
        if stage.stage_number != 0:
            return stage
    return None


def ordered_pool_stage_entries(db: Session, stage: TournamentStage) -> list[TournamentEntry]:
    """Best-first standings for a pool/swiss stage (read-only; no new TB sims)."""
    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    if not entries:
        return []
    groups = list(
        db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    )
    if groups:
        from backend.sim.group_tiebreakers import resolve_group_standings_preview

        ordered: list[TournamentEntry] = []
        for group in sorted(groups, key=lambda row: (row.name or "", row.id)):
            ordered.extend(
                resolve_group_standings_preview(db, stage, entries, group_id=group.id)
            )
        return ordered

    # Ungrouped table — rank by wins then seed (same spirit as advancement helpers).
    wins = _pool_stage_wins_simple(db, stage.id)
    return sorted(
        entries,
        key=lambda entry: (-wins.get(entry.team_id or 0, 0), entry.seed or 10_000, entry.team_id or 0),
    )


def _pool_stage_wins_simple(db: Session, stage_id: int) -> dict[int, int]:
    """Wins from finalized stage games (regulation + tiebreakers)."""
    wins: dict[int, int] = {}
    for tournament_game in db.scalars(
        select(TournamentGame).where(TournamentGame.stage_id == stage_id)
    ).all():
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        home_score = game.home_score or 0
        away_score = game.away_score or 0
        if home_score == away_score:
            continue
        winner_id = game.home_team_id if home_score > away_score else game.away_team_id
        if winner_id is not None:
            wins[winner_id] = wins.get(winner_id, 0) + 1
    return wins


def _champion_entry_on_stage(db: Session, stage_id: int) -> TournamentEntry | None:
    return db.scalar(
        select(TournamentEntry)
        .where(
            and_(
                TournamentEntry.stage_id == stage_id,
                TournamentEntry.status == "champion",
            )
        )
        .order_by(TournamentEntry.id.desc())
    )


def _stage_entry_count(db: Session, stage_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage_id)
        )
        or 0
    )


def tournament_champion_entry(db: Session, tournament_id: int | None) -> TournamentEntry | None:
    """Return the champion entry from the tournament's final stage, if any.

    Prefer an explicit ``champion`` status on the deepest stage. When that stage
    is a completed pool with no crowned entry, use the table leader. Never fall
    back to earlier-stage bracket champions while a later completed stage with
    entries exists (SIM-446 Euro / Estonia).
    """
    if tournament_id is None:
        return None

    final = tournament_final_stage(db, tournament_id)
    if final is not None:
        on_final = _champion_entry_on_stage(db, final.id)
        if on_final is not None:
            return on_final
        if is_pool_like_stage(final) and final.status == "complete":
            ordered = ordered_pool_stage_entries(db, final)
            if ordered:
                return ordered[0]
        # Completed final stage with a field — intermediate "champion" rows do not count.
        if final.status == "complete" and _stage_entry_count(db, final.id) > 0:
            return _wbl_conference_i_table_champion(db, tournament_id)

    entry = db.scalar(
        select(TournamentEntry)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .where(
            and_(
                TournamentEntry.tournament_id == tournament_id,
                TournamentEntry.status == "champion",
            )
        )
        .order_by(TournamentStage.stage_number.desc(), TournamentEntry.id.desc())
    )
    if entry is not None:
        return entry
    return _wbl_conference_i_table_champion(db, tournament_id)


def tournament_champion_entries_by_id(
    db: Session, tournament_ids: list[int] | set[int] | tuple[int, ...]
) -> dict[int, TournamentEntry]:
    """Map tournament_id → final-stage champion entry (highest stage_number wins)."""
    ids = [tournament_id for tournament_id in tournament_ids if tournament_id is not None]
    if not ids:
        return {}
    found: dict[int, TournamentEntry] = {}
    for tournament_id in ids:
        entry = tournament_champion_entry(db, tournament_id)
        if entry is not None:
            found[tournament_id] = entry
    return found


def _wbl_conference_i_table_champion(db: Session, tournament_id: int) -> TournamentEntry | None:
    """Conference I's table leader is the Big XII year champion."""
    from backend.models import Tournament
    from backend.wbl import FAMILY_KEY, conference_i_table_leader_entry

    tournament = db.get(Tournament, tournament_id)
    if tournament is None or (tournament.family_key or "") != FAMILY_KEY:
        return None
    return conference_i_table_leader_entry(db, tournament, allow_simulation=False)


def tournament_champion_team(db: Session, tournament_id: int | None) -> Team | None:
    """Load the overall tournament champion team, if any."""
    champion_entry = tournament_champion_entry(db, tournament_id)
    return db.get(Team, champion_entry.team_id) if champion_entry else None


def stage_champion_entry(db: Session, tournament_id: int | None, stage_number: int) -> TournamentEntry | None:
    """Champion entry on one stage, if that stage has crowned a winner."""
    if tournament_id is None:
        return None
    return db.scalar(
        select(TournamentEntry)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .where(
            and_(
                TournamentEntry.tournament_id == tournament_id,
                TournamentStage.stage_number == int(stage_number),
                TournamentEntry.status == "champion",
            )
        )
        .order_by(TournamentEntry.id.desc())
    )


def stage_champion_team(db: Session, tournament_id: int | None, stage_number: int) -> Team | None:
    """Team marked champion on one stage."""
    entry = stage_champion_entry(db, tournament_id, stage_number)
    return db.get(Team, entry.team_id) if entry else None


def stage_runner_up_team(db: Session, tournament_id: int | None, stage_number: int) -> Team | None:
    """Non-champion side of that stage's last final, else the lowest-seed elimination."""
    entry = stage_champion_entry(db, tournament_id, stage_number)
    if entry is None:
        return None
    max_round = db.scalar(
        select(func.max(TournamentGame.round_number)).where(TournamentGame.stage_id == entry.stage_id)
    )
    if max_round is not None:
        final_games = db.scalars(
            select(TournamentGame).where(
                and_(
                    TournamentGame.stage_id == entry.stage_id,
                    TournamentGame.round_number == max_round,
                )
            )
        ).all()
        for tournament_game in final_games:
            game = db.get(Game, tournament_game.game_id)
            if game is None or game.status != "final":
                continue
            if game.home_team_id == entry.team_id:
                return db.get(Team, game.away_team_id)
            if game.away_team_id == entry.team_id:
                return db.get(Team, game.home_team_id)
    runner_up_entry = db.scalar(
        select(TournamentEntry)
        .where(
            and_(
                TournamentEntry.stage_id == entry.stage_id,
                TournamentEntry.status == "eliminated",
            )
        )
        .order_by(TournamentEntry.seed.asc())
    )
    return db.get(Team, runner_up_entry.team_id) if runner_up_entry else None
