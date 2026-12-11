"""
FILE GUIDE — clone drafts for Create League and Create Tournament
=================================================================
What this file does:
    Builds the JSON body ``POST /api/leagues`` and ``POST /api/tournaments``
    already accept, copied from an existing competition. The new id is assigned
    only when that POST runs, after the commissioner renames the draft.

Who calls it:
    ``GET /api/leagues/{id}/clone-template`` and
    ``GET /api/tournaments/{id}/clone-template``.

Key concepts:
    - League clubs default to empty placeholder rows (division filled in).
      ``copy_clubs`` copies name, nickname, abbreviation, city, and country only.
    - Tournament clone is a new event with the clock season, not the recurrence
      spawner and not franchise expansion.
    - Standings, games, box scores, bound entries, and played qualifier results
      stay on the source.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.creation import league_playoff_summary
from backend.models import (
    BerthRecipe,
    CurrentSeasonState,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSubLeague,
    QualifierSpot,
    RelegationRule,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentGroup,
)
from backend.qualifier_targets import clone_qualifier_spot_payload
from backend.rule_pack import pack_from_league, pack_to_dict
from backend.tournament_recurrence import strip_stage_runtime_config


def _division_names(db: Session, division_id: int | None) -> tuple[str | None, str | None]:
    if division_id is None:
        return None, None
    division = db.get(LeagueDivision, division_id)
    if division is None:
        return None, None
    subleague = db.get(LeagueSubLeague, division.subleague_id) if division.subleague_id else None
    return (subleague.name if subleague is not None else None, division.name)


def _relegation_clone_rules(db: Session, league_id: int) -> list[dict[str, Any]]:
    """Create-league rule rows. Wildcard companions collapse onto the parent rule."""
    rules = list(
        db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == league_id)).all()
    )
    wildcards = [rule for rule in rules if rule.rule_type == "wildcard"]
    consumed: set[int] = set()
    payloads: list[dict[str, Any]] = []
    for rule in rules:
        if rule.rule_type == "wildcard" or rule.id in consumed:
            continue
        companion = next(
            (
                wildcard
                for wildcard in wildcards
                if wildcard.id not in consumed
                and wildcard.from_division_id == rule.from_division_id
                and wildcard.to_league_id == rule.to_league_id
                and wildcard.to_division_id == rule.to_division_id
            ),
            None,
        )
        if companion is not None:
            consumed.add(companion.id)
        target = db.get(League, rule.to_league_id)
        from_sub, from_div = _division_names(db, rule.from_division_id)
        to_sub, to_div = _division_names(db, rule.to_division_id)
        payload: dict[str, Any] = {
            "rule_type": rule.rule_type,
            "spots": rule.spots,
            "to_league_id": rule.to_league_id,
            "to_league_name": target.name if target is not None else None,
            "to_subleague": to_sub or "Main",
            "to_division": to_div or "Main",
            "league_scope": rule.from_division_id is None,
            "include_wildcard": companion is not None,
            "wildcard_spots": companion.spots if companion is not None else 1,
        }
        if rule.from_division_id is not None:
            payload["from_subleague"] = from_sub
            payload["from_division"] = from_div
        if rule.rule_type == "playoff" and rule.tournament_id is not None:
            payload["tournament_id"] = rule.tournament_id
        if isinstance(getattr(rule, "tiebreakers", None), list) and rule.tiebreakers:
            payload["tiebreakers"] = list(rule.tiebreakers)
        if getattr(rule, "start_season", None) is not None:
            payload["start_season"] = int(rule.start_season)
        payloads.append(payload)
    return payloads


def _team_row(team: Team, *, copy_clubs: bool) -> dict[str, Any]:
    subleague = team.subleague.name if team.subleague is not None else ""
    division = team.division.name if team.division is not None else ""
    if not copy_clubs:
        return {
            "name": "",
            "nick_name": "",
            "abbreviation": "",
            "country": "",
            "city": "",
            "subleague": subleague,
            "division": division,
        }
    return {
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "country": team.country,
        "city": team.city or "",
        "subleague": subleague,
        "division": division,
    }


def build_league_clone_template(db: Session, league: League, *, copy_clubs: bool = False) -> dict[str, Any]:
    """POST /api/leagues body copied from ``league``. No standings, games, or rosters."""
    schedule_config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league.id))
    if schedule_config is None:
        schedule: dict[str, Any] = {"config_type": "total_games", "total_games": 162}
    else:
        schedule = {
            "config_type": schedule_config.config_type,
            "total_games": schedule_config.total_games,
            "games_vs_division": schedule_config.games_vs_division,
            "games_vs_same_subleague": schedule_config.games_vs_same_subleague,
            "games_vs_other_subleague": schedule_config.games_vs_other_subleague,
        }

    subleagues = list(
        db.scalars(
            select(LeagueSubLeague)
            .where(LeagueSubLeague.league_id == league.id)
            .order_by(LeagueSubLeague.id.asc())
        ).all()
    )
    divisions = list(
        db.scalars(
            select(LeagueDivision)
            .where(LeagueDivision.league_id == league.id)
            .order_by(LeagueDivision.id.asc())
        ).all()
    )
    divisions_by_sub: dict[int | None, list[LeagueDivision]] = {}
    for division in divisions:
        divisions_by_sub.setdefault(division.subleague_id, []).append(division)
    subleague_payloads = [
        {
            "name": subleague.name,
            "divisions": [{"name": division.name} for division in divisions_by_sub.get(subleague.id, [])]
            or [{"name": subleague.name}],
        }
        for subleague in subleagues
    ]
    if not subleague_payloads:
        fallback = (league.abbreviation or league.name or "Main").strip() or "Main"
        subleague_payloads = [{"name": fallback, "divisions": [{"name": fallback}]}]

    teams = list(
        db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id.asc())).all()
    )
    playoff = dict(league_playoff_summary(db, league.id))
    playoff.pop("tournament_id", None)

    payload: dict[str, Any] = {
        "name": league.name,
        "abbreviation": league.abbreviation,
        "region": league.region,
        "type": league.type,
        "level": league.level,
        "prestige": league.prestige,
        "logo_path": league.logo_path,
        "color_primary": league.color_primary,
        "color_secondary": league.color_secondary,
        "max_teams_per_division": league.max_teams_per_division,
        **pack_to_dict(pack_from_league(league)),
        "schedule": schedule,
        "subleagues": subleague_payloads,
        "teams": [_team_row(team, copy_clubs=copy_clubs) for team in teams],
        "playoff": playoff,
    }
    rules = _relegation_clone_rules(db, league.id)
    if rules:
        payload["relegation_rules"] = rules
    return payload


def _clock_season(db: Session, fallback: int) -> int:
    state = db.get(CurrentSeasonState, 1)
    if state is None or state.season is None:
        return int(fallback)
    return int(state.season)


def _stage_config_without_bound_entries(config: dict | None) -> dict[str, Any]:
    """Stage settings only. Drop series progress and clubs locked into last year's groups."""
    cleaned = strip_stage_runtime_config(config)
    groups = []
    for spec in cleaned.get("groups") or []:
        if not isinstance(spec, dict):
            continue
        groups.append({key: value for key, value in spec.items() if key != "team_ids"})
    if "groups" in cleaned:
        cleaned["groups"] = groups
    cleaned.pop("team_ids", None)
    return cleaned


def _host_sites(source: Tournament) -> list[dict[str, Any]]:
    sites = list(source.host_sites or [])
    if sites:
        return sites
    if source.host_nation_id is None and source.host_ballpark_id is None:
        return []
    return [{"nation_id": source.host_nation_id, "ballpark_id": source.host_ballpark_id}]


def build_tournament_clone_template(db: Session, source: Tournament) -> dict[str, Any]:
    """POST /api/tournaments body for a new id. Season is the world clock year.

    This is not the recurrence spawner: it does not advance hosts or copy a
    later edition of the same event. Family ladder keys stay off the draft.
    """
    from backend.berth_recipes import recipe_clone_payload

    stages = sorted(
        (stage for stage in source.stages if stage.stage_number != 0),
        key=lambda stage: stage.stage_number,
    )
    stage_numbers = {stage.id: stage.stage_number for stage in stages}
    stage_payloads: list[dict[str, Any]] = []
    for stage in stages:
        rules = db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)
        ).all()
        groups = [{"name": group.name} for group in stage.groups]
        stage_payloads.append(
            {
                "stage_number": stage.stage_number,
                "name": stage.name,
                "format": stage.format,
                "config": _stage_config_without_bound_entries(stage.config),
                "status": "pending",
                "current_bracket_round": None,
                "groups": groups,
                "advancement_rules": [
                    {
                        "to_stage": stage_numbers[rule.to_stage_id],
                        "from_group": _group_name(db, rule.from_group_id),
                        "to_group": _group_name(db, rule.to_group_id),
                        "qualifier_type": rule.qualifier_type,
                        "spots": rule.spots,
                    }
                    for rule in rules
                    if rule.to_stage_id in stage_numbers
                ],
            }
        )

    season = _clock_season(db, int(source.season))
    qualifier_spots = []
    for spot in db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == source.id)).all():
        if getattr(spot, "recipe_id", None) is not None:
            continue
        cloned = clone_qualifier_spot_payload(db, spot, source=source, clone_season=season)
        cloned.pop("assigned_team_id", None)
        if getattr(spot, "source_stage_number", None) is not None:
            cloned["source_stage_number"] = spot.source_stage_number
        qualifier_spots.append(cloned)

    berth_recipes = [
        recipe_clone_payload(recipe)
        for recipe in db.scalars(
            select(BerthRecipe).where(BerthRecipe.source_tournament_id == source.id).order_by(BerthRecipe.id)
        ).all()
    ]

    entry_config = copy.deepcopy(source.entry_config) if isinstance(source.entry_config, dict) else source.entry_config
    payload: dict[str, Any] = {
        "name": source.name,
        "abbreviation": source.abbreviation,
        "type": source.type,
        "team_source": source.team_source,
        "age_band": source.age_band,
        "age_year": source.age_year,
        "season": season,
        "phase": source.phase,
        "league_id": source.league_id,
        "entry_config": entry_config,
        "logo_path": source.logo_path,
        "status": "upcoming",
        "is_recurring": bool(source.is_recurring),
        "recurrence_years": source.recurrence_years,
        "host_cities": source.host_cities,
        "host_city_rotation": source.host_city_rotation,
        "host_sites": _host_sites(source),
        "host_recurrence": source.host_recurrence or "clear",
        "prestige": source.prestige,
        "stages": stage_payloads,
        "qualifier_spots": qualifier_spots,
        "berth_recipes": berth_recipes,
    }
    if source.rule_pack:
        payload["rule_pack"] = copy.deepcopy(source.rule_pack)
    return payload


def _group_name(db: Session, group_id: int | None) -> str | None:
    if group_id is None:
        return None
    group = db.get(TournamentGroup, group_id)
    return group.name if group is not None else None
