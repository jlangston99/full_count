# =============================================================================
# FILE GUIDE — backend/sim/national_entries.py
# =============================================================================
# What this file does:
#   Fills international tournaments with *national teams* — one team per
#   country, created on the fly from Nation records if they do not exist yet.
#
# In plain English:
#   Events like the World Cup use countries, not club franchises. This file
#   reads which nations are invited (from tournament config), builds or finds
#   a national Team for each, assigns seeds and pool groups, and creates
#   TournamentEntry rows so the tournament engine can run games.
# =============================================================================

from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.logo_utils import resolve_logo_path
from backend.national_branding import refresh_national_team_branding
from backend.models import Nation, Team, Tournament, TournamentEntry, TournamentGroup, TournamentStage
from backend.nation_ratings import (
    apply_official_elo_snapshot,
    nation_id_for_team,
    rating_for_team,
    rating_lookup,
    rating_lookup_at_event_start,
)


# -----------------------------------------------------------------------------
# National team creation
# -----------------------------------------------------------------------------


def get_or_create_national_team(db: Session, nation: Nation) -> Team:
    """Find or create the national Team row representing a country."""
    team = db.scalar(
        select(Team).where(
            and_(
                Team.league_id.is_(None),
                Team.name == nation.name,
                Team.country == nation.name,
            )
        )
    )
    if team is not None:
        if refresh_national_team_branding(db, team):
            db.flush()
        return team

    logo_path, color_primary, color_secondary = resolve_logo_path("nations", nation.name, nation.abbreviation)
    team = Team(
        name=nation.name,
        nick_name="",
        abbreviation=nation.abbreviation or nation.name[:3].upper(),
        league_id=None,
        subleague_id=None,
        division_id=None,
        country=nation.name,
        logo_path=logo_path,
        color_primary=color_primary,
        color_secondary=color_secondary,
    )
    db.add(team)
    db.flush()
    return team


# -----------------------------------------------------------------------------
# Seeding and resolution
# -----------------------------------------------------------------------------


def _group_lookup(db: Session, stage: TournamentStage) -> dict[str, TournamentGroup]:
    """Map group name → TournamentGroup for a stage."""
    groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    return {group.name: group for group in groups}


def _ordered_national_teams(
    db: Session,
    teams: list[Team],
    *,
    seeding_order: str,
    lookup: dict[int, dict[str, float | int]] | None = None,
) -> list[Team]:
    """Sort national teams by Elo rating or leave config order unchanged."""
    if seeding_order == "national_ranking":
        ratings = lookup if lookup is not None else rating_lookup(db)

        def sort_key(team: Team) -> tuple[float, str]:
            nation_id = nation_id_for_team(db, team)
            rating = ratings.get(nation_id, {}).get("elo_rating", 0) if nation_id is not None else 0
            return (-float(rating), team.name)

        return sorted(teams, key=sort_key)
    return teams


def resolve_national_teams(db: Session, tournament: Tournament) -> list[tuple[Team, int, int | None]]:
    """Resolve national entrants from entry_config groups or flat nation_ids."""
    config = tournament.entry_config or {}
    seeding_order = (config.get("seeding") or {}).get("order", "config_order")
    groups = config.get("groups") or []
    resolved: list[tuple[Team, int, int | None]] = []
    seed = 1
    ranking_lookup = (
        rating_lookup_at_event_start(db, tournament)
        if seeding_order == "national_ranking"
        else None
    )

    if groups:
        for group_spec in groups:
            nation_ids = group_spec.get("nation_ids") or []
            group_teams: list[Team] = []
            for nation_id in nation_ids:
                nation = db.get(Nation, int(nation_id))
                if nation is None:
                    continue
                group_teams.append(get_or_create_national_team(db, nation))
            for team in _ordered_national_teams(
                db, group_teams, seeding_order=seeding_order, lookup=ranking_lookup
            ):
                resolved.append((team, seed, None))
                seed += 1
        return resolved

    nation_ids = config.get("nation_ids") or []
    flat_teams: list[Team] = []
    for nation_id in nation_ids:
        nation = db.get(Nation, int(nation_id))
        if nation is None:
            continue
        flat_teams.append(get_or_create_national_team(db, nation))
    for team in _ordered_national_teams(
        db, flat_teams, seeding_order=seeding_order, lookup=ranking_lookup
    ):
        resolved.append((team, seed, None))
        seed += 1
    return resolved


# -----------------------------------------------------------------------------
# Entry assembly
# -----------------------------------------------------------------------------


def assemble_national_entries(db: Session, tournament: Tournament) -> Tournament:
    """Create tournament entries for a national-sourced event from entry_config."""
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        return tournament

    existing = db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    if existing:
        return tournament

    config = tournament.entry_config or {}
    groups_config = config.get("groups") or []
    seeding_order = (config.get("seeding") or {}).get("order", "config_order")
    group_by_name = _group_lookup(db, stage) if groups_config else {}
    # Lock official Elo/rank at assembly (= calendar phase start for this event).
    official_lookup = rating_lookup_at_event_start(db, tournament)
    created = False

    if groups_config:
        seed = 1
        for group_spec in groups_config:
            group = group_by_name.get(group_spec["name"])
            if group is None:
                continue
            group_teams: list[Team] = []
            for nation_id in group_spec.get("nation_ids") or []:
                nation = db.get(Nation, int(nation_id))
                if nation is None:
                    continue
                group_teams.append(get_or_create_national_team(db, nation))
            for team in _ordered_national_teams(
                db, group_teams, seeding_order=seeding_order, lookup=official_lookup
            ):
                entry = TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
                apply_official_elo_snapshot(entry, rating_for_team(db, team, lookup=official_lookup))
                db.add(entry)
                seed += 1
                created = True
    else:
        for team, seed, _group_id in resolve_national_teams(db, tournament):
            entry = TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
            apply_official_elo_snapshot(entry, rating_for_team(db, team, lookup=official_lookup))
            db.add(entry)
            created = True

    if created:
        tournament.status = "in_progress"
    db.flush()
    return tournament
