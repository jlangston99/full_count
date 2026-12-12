from __future__ import annotations

"""
FILE GUIDE — create leagues and tournaments from data
=====================================================
What this file does:
    Builds League and Tournament database rows from JSON payloads or CSV imports.
    Handles subleagues, divisions, stages, groups, advancement rules, and
    qualifier spots.

Who calls it:
    Admin API routers, seed/postseason scripts, and CSV import endpoints.

Key concepts:
    - Payload: structured dict describing one league or tournament to create.
    - team_source: club vs national determines which teams can enter.
"""

import copy
import csv
import io
import json
import math
from datetime import date
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.enums import LeagueRegion, LeagueType, TournamentTeamSource
from backend.logo_utils import resolve_logo_path
from backend.rule_pack import league_rules_from_create_payload, pack_to_dict, tournament_rule_pack_from_payload
from backend.models import (
    BerthRecipe,
    BoxScoreLinePlayer,
    CurrentSeasonState,
    Game,
    GameLog,
    GamePlayArchive,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSubLeague,
    PlayerMilestone,
    PlayerTournamentStats,
    QualifierSpot,
    RelegationPlayoff,
    RelegationRule,
    SeasonAward,
    SeasonSchedule,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentAlmanac,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
    YouthRosterSlot,
)
from backend.tournament_recurrence import resolve_create_recurrence, strip_stage_runtime_config
from backend.tournament_host_selection import apply_host_payload
from backend.qualifier_targets import (
    bind_pending_qualifier_spots,
    expand_qualifier_destinations,
    intended_series_key,
    normalize_series_key,
    source_league_id_for_qualifier,
)
from backend.prestige import (
    clamp_prestige,
    resolve_league_prestige_default,
    resolve_tournament_prestige_default,
)
from backend.region_data import canonicalize_league_region
from backend.seed_data import (
    league_playoff_bracket_config,
    league_playoff_uses_subleague_pods,
    single_division_entry_config,
    split_wildcard_spots_across_subleagues,
    winners_rule,
)


_VALID_LEAGUE_REGIONS = {region.value for region in LeagueRegion}
_LEGACY_LEAGUE_TYPE_ALIASES = {
    "major": LeagueType.CLUB.value,
    "club": LeagueType.CLUB.value,
    "national": LeagueType.NATIONAL.value,
}

_VALID_RELEGATION_RULE_TYPES = frozenset({"bottom_n", "top_n", "playoff", "wildcard", "manual"})


def _create_relegation_playoff_tournament(
    db: Session,
    *,
    league: League,
    spots: int,
    wildcard_spots: int = 0,
    series_length: int = 5,
    name: str | None = None,
) -> Tournament:
    """Create a club tournament the commissioner can run for a relegation playoff rule."""
    field_size = max(1, int(spots)) + max(0, int(wildcard_spots))
    if not _is_power_of_two(field_size):
        raise ValueError(
            f"Relegation playoff field size must be 2, 4, or 8 (got {field_size} = "
            f"{spots} playoff + {wildcard_spots} wildcard)."
        )
    series = int(series_length or 5)
    if series not in {1, 3, 5, 7}:
        raise ValueError("Relegation playoff series_length must be 1, 3, 5, or 7.")

    entry_rules: list[dict[str, Any]] = [
        {"scope": "league", "scope_id": None, "selection": "top_n", "spots": int(spots), "after": 0}
    ]
    if wildcard_spots:
        entry_rules.append(
            {
                "scope": "league",
                "scope_id": None,
                "selection": "wildcard",
                "spots": int(wildcard_spots),
                "after": int(spots),
            }
        )
    entry_config = {
        "rules": entry_rules,
        "seeding": {
            "order": "rule_order",
            "bracket": "standard",
            "wildcards_seeded_last": bool(wildcard_spots),
        },
    }

    season_state = db.get(CurrentSeasonState, 1)
    season = int(season_state.season if season_state else 2000)
    abbr = (league.abbreviation or "LG").upper()
    tournament_name = (name or f"{abbr} Relegation Playoff").strip()
    playoff_abbr = f"{abbr}RP"[:8]

    return create_tournament_from_payload(
        db,
        {
            "name": tournament_name,
            "abbreviation": playoff_abbr,
            "type": "postseason_i",
            "team_source": TournamentTeamSource.CLUB,
            "phase": "postseason_i",
            "league_id": league.id,
            "season": season,
            "is_recurring": True,
            "recurrence_years": 1,
            "entry_config": entry_config,
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Relegation Playoff",
                    "format": "single_elim",
                    "config": league_playoff_bracket_config(
                        team_count=field_size,
                        avoid_divisional_matchups=False,
                        games_per_round=series,
                    ),
                }
            ],
        },
    )


def apply_relegation_rules_from_payload(
    db: Session,
    league: League,
    rule_payloads: list[dict[str, Any]],
    *,
    division_lookup: dict[tuple[str, str], LeagueDivision] | None = None,
    default_placement: tuple[str, str] | None = None,
    replace_existing: bool = False,
) -> list[RelegationRule]:
    """
    Create RelegationRule rows for a league from authoring payloads.

    Supports optional wildcard companion rules and create/attach tournament for playoff type.
    """
    if replace_existing:
        existing = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == league.id)).all()
        if existing:
            rule_ids = [rule.id for rule in existing]
            playoffs = db.scalars(select(RelegationPlayoff).where(RelegationPlayoff.rule_id.in_(rule_ids))).all()
            for playoff in playoffs:
                db.delete(playoff)
            for rule in existing:
                db.delete(rule)
            db.flush()

    if not rule_payloads:
        return []

    if division_lookup is None:
        divisions = db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league.id)).all()
        subleagues = {
            row.id: row
            for row in db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league.id)).all()
        }
        division_lookup = {}
        for division in divisions:
            sub = subleagues.get(division.subleague_id)
            if sub:
                division_lookup[(sub.name, division.name)] = division

    if default_placement is None:
        if division_lookup:
            first_key = next(iter(division_lookup))
            default_placement = first_key
        else:
            default_placement = (league.abbreviation or league.name, league.abbreviation or league.name)

    name_to_division = {f"{sub}:{div}": division for (sub, div), division in division_lookup.items()}
    league_by_name = {row.name: row for row in db.scalars(select(League)).all()}
    league_by_name[league.name] = league
    created: list[RelegationRule] = []

    for rule_payload in rule_payloads:
        rule_type = str(rule_payload.get("rule_type") or "manual").strip()
        if rule_type not in _VALID_RELEGATION_RULE_TYPES:
            raise ValueError(f"Invalid relegation rule_type {rule_type!r}.")
        spots = max(1, int(rule_payload.get("spots") or 1))
        target_league = league_by_name.get(rule_payload.get("to_league_name"))
        if rule_payload.get("to_league_id") is not None:
            target_league = db.get(League, int(rule_payload["to_league_id"])) or target_league
        target_division = None
        if target_league and rule_payload.get("to_subleague") and rule_payload.get("to_division"):
            division_key = f"{rule_payload['to_subleague']}:{rule_payload['to_division']}"
            if target_league.id == league.id:
                target_division = name_to_division.get(division_key)
            else:
                target_division = db.scalar(
                    select(LeagueDivision)
                    .join(LeagueSubLeague, LeagueDivision.subleague_id == LeagueSubLeague.id)
                    .where(
                        LeagueDivision.league_id == target_league.id,
                        LeagueSubLeague.name == rule_payload["to_subleague"],
                        LeagueDivision.name == rule_payload["to_division"],
                    )
                )
            # Plain: UI defaults to_subleague "Main"; many leagues use another name.
            if target_division is None and rule_payload.get("to_division"):
                matches = db.scalars(
                    select(LeagueDivision).where(
                        LeagueDivision.league_id == target_league.id,
                        LeagueDivision.name == rule_payload["to_division"],
                    )
                ).all()
                if len(matches) == 1:
                    target_division = matches[0]
        if rule_payload.get("to_division_id") is not None:
            target_division = db.get(LeagueDivision, int(rule_payload["to_division_id"])) or target_division

        from_key = (
            f"{rule_payload.get('from_subleague') or default_placement[0]}:"
            f"{rule_payload.get('from_division') or default_placement[1]}"
        )
        from_division = name_to_division.get(from_key)
        if rule_payload.get("from_division_id") is not None:
            from_division = db.get(LeagueDivision, int(rule_payload["from_division_id"])) or from_division
        # Whole-league scope when author explicitly clears division or sets scope=league.
        if rule_payload.get("scope") == "league" or rule_payload.get("from_division_id") is False:
            from_division = None
        if rule_payload.get("league_scope"):
            from_division = None

        tournament_id = rule_payload.get("tournament_id")
        if tournament_id == "":
            tournament_id = None
        if tournament_id is not None:
            tournament_id = int(tournament_id)
            if db.get(Tournament, tournament_id) is None:
                raise ValueError(f"Tournament {tournament_id} not found for relegation playoff rule.")

        include_wildcard = bool(rule_payload.get("include_wildcard"))
        wildcard_spots = max(0, int(rule_payload.get("wildcard_spots") or (1 if include_wildcard else 0)))
        if include_wildcard and wildcard_spots <= 0:
            wildcard_spots = 1

        if rule_type == "playoff" and rule_payload.get("create_tournament") and not tournament_id:
            tournament = _create_relegation_playoff_tournament(
                db,
                league=league,
                spots=spots,
                wildcard_spots=wildcard_spots if include_wildcard else 0,
                series_length=int(rule_payload.get("series_length") or 5),
                name=rule_payload.get("tournament_name"),
            )
            tournament_id = tournament.id

        from backend.sim.tiebreaker_criteria import normalize_tiebreakers

        authored_tiebreakers = normalize_tiebreakers(rule_payload.get("tiebreakers"))

        # If target division name did not resolve and the destination has exactly
        # one division, bind it so promo/rel moves keep a division_id.
        if target_league is not None and target_division is None:
            dest_divisions = db.scalars(
                select(LeagueDivision)
                .where(LeagueDivision.league_id == target_league.id)
                .order_by(LeagueDivision.id)
            ).all()
            if len(dest_divisions) == 1:
                target_division = dest_divisions[0]

        start_season_raw = rule_payload.get("start_season")
        start_season = None
        if start_season_raw not in (None, ""):
            start_season = int(start_season_raw)

        rule = RelegationRule(
            from_league_id=league.id,
            from_division_id=from_division.id if from_division else None,
            to_league_id=target_league.id if target_league else league.id,
            to_division_id=target_division.id if target_division else None,
            spots=spots,
            rule_type=rule_type,
            tournament_id=tournament_id if rule_type == "playoff" else None,
            tiebreakers=authored_tiebreakers,
            start_season=start_season,
        )
        db.add(rule)
        db.flush()
        created.append(rule)

        if include_wildcard and rule_type in {"playoff", "top_n", "bottom_n"}:
            companion = RelegationRule(
                from_league_id=league.id,
                from_division_id=from_division.id if from_division else None,
                to_league_id=target_league.id if target_league else league.id,
                to_division_id=target_division.id if target_division else None,
                spots=wildcard_spots,
                rule_type="wildcard",
                tournament_id=None,
                tiebreakers=authored_tiebreakers,
                start_season=start_season,
            )
            db.add(companion)
            db.flush()
            created.append(companion)

        # Optional reciprocal bottom_n on the target league (top_n authoring only).
        if (
            bool(rule_payload.get("create_reciprocal"))
            and rule_type == "top_n"
            and target_league is not None
            and target_league.id != league.id
        ):
            reciprocal = _ensure_reciprocal_bottom_n(
                db,
                source_league=league,
                target_league=target_league,
                spots=spots,
                start_season=start_season,
                tiebreakers=authored_tiebreakers,
                source_from_division=from_division,
                target_landing_division=target_division,
                league_scope=from_division is None,
            )
            if reciprocal is not None:
                created.append(reciprocal)

    return created


def _ensure_reciprocal_bottom_n(
    db: Session,
    *,
    source_league: League,
    target_league: League,
    spots: int,
    start_season: int | None,
    tiebreakers: list[str] | None,
    source_from_division: LeagueDivision | None,
    target_landing_division: LeagueDivision | None,
    league_scope: bool,
) -> RelegationRule | None:
    """
    Ensure the destination league has a matching bottom_n back to the source.

    Reuses an existing same-spots bottom_n (updates start_season / tiebreakers)
    instead of duplicating when the checkbox is saved again.
    """
    existing = db.scalars(
        select(RelegationRule).where(
            RelegationRule.from_league_id == target_league.id,
            RelegationRule.to_league_id == source_league.id,
            RelegationRule.rule_type == "bottom_n",
            RelegationRule.spots == spots,
        )
    ).all()
    if existing:
        for row in existing:
            row.start_season = start_season
            if tiebreakers is not None:
                row.tiebreakers = tiebreakers
        db.flush()
        return existing[0]

    reciprocal_to_division = source_from_division
    if reciprocal_to_division is None:
        source_divisions = db.scalars(
            select(LeagueDivision)
            .where(LeagueDivision.league_id == source_league.id)
            .order_by(LeagueDivision.id)
        ).all()
        if len(source_divisions) == 1:
            reciprocal_to_division = source_divisions[0]

    reciprocal_from_division = None if league_scope else target_landing_division

    reciprocal = RelegationRule(
        from_league_id=target_league.id,
        from_division_id=reciprocal_from_division.id if reciprocal_from_division else None,
        to_league_id=source_league.id,
        to_division_id=reciprocal_to_division.id if reciprocal_to_division else None,
        spots=spots,
        rule_type="bottom_n",
        tournament_id=None,
        tiebreakers=tiebreakers,
        start_season=start_season,
    )
    db.add(reciprocal)
    db.flush()
    return reciprocal


def _complete_team_payload(team_payload: dict[str, Any]) -> bool:
    """True when a create-league team row has the identity columns the Team model requires."""
    return all(
        str(team_payload.get(key) or "").strip()
        for key in ("name", "nick_name", "abbreviation", "country")
    )


def _normalize_league_type(raw: Any) -> str:
    """Map authoring aliases to Club/National; default new leagues to Club."""
    if raw is None or str(raw).strip() == "":
        return LeagueType.CLUB.value
    text = str(raw).strip()
    aliased = _LEGACY_LEAGUE_TYPE_ALIASES.get(text.lower())
    if aliased is not None:
        return aliased
    if text in {LeagueType.CLUB.value, LeagueType.NATIONAL.value}:
        return text
    return LeagueType.CLUB.value


def _validate_league_region(region: Any, db: Session | None = None) -> str:
    """Accept world-map LeagueRegion values, custom regions, or a nations.csv country name."""
    value = str(region or "").strip()
    canonical = canonicalize_league_region(value, db=db)
    if canonical is None:
        allowed = ", ".join(sorted(_VALID_LEAGUE_REGIONS))
        raise ValueError(
            f"Region must be a world-map region ({allowed}), a custom region, "
            "or a nation name from the catalog."
        )
    return canonical


def _is_power_of_two(value: int) -> bool:
    return value >= 2 and (value & (value - 1)) == 0


def _normalize_playoff_seeding_order(value: Any) -> str:
    """Map Create/Edit League seeding choice onto entry_config seeding.order.

    Accepts a playoff payload dict, a seeding dict, or a raw order string.
    """
    if isinstance(value, dict):
        raw = value.get("seeding_order")
        if raw is None and isinstance(value.get("seeding"), dict):
            raw = value["seeding"].get("order")
        elif raw is None:
            raw = value.get("order")
    else:
        raw = value
    order = str(raw or "rule_order").strip()
    if order == "winners_first":
        return "rule_order"
    if order in {"league_standing", "rule_order", "division_standing"}:
        return order
    return "rule_order"


def _subleague_pod_count(subleague_count: int, team_count: int) -> int | None:
    """Return 2 or 4 when subleague pods apply; else None (mixed / single bracket)."""
    if league_playoff_uses_subleague_pods(subleague_count, team_count):
        return int(subleague_count)
    return None


def _division_winners_wildcards_entry_config(
    divisions: list[dict[str, Any]] | list[str],
    *,
    wildcard_spots: int = 0,
    seeding_order: str = "rule_order",
    subleague_names: list[str] | None = None,
    division_standings_basis: str = "overall",
) -> dict[str, Any]:
    """Build entry_config: one top spot per division, plus wildcards (per subleague when 2+).

    ``divisions`` may be plain name strings (legacy) or dicts with ``name`` /
    ``subleague_name`` for disambiguation across subleagues.
    """
    normalized_divisions: list[dict[str, Any]] = []
    for item in divisions:
        if isinstance(item, str):
            normalized_divisions.append({"name": item})
        else:
            normalized_divisions.append(dict(item))

    rules: list[dict[str, Any]] = []
    for row in normalized_divisions:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        rule: dict[str, Any] = {
            "scope": "division",
            "division_name": name,
            "selection": "top_n",
            "spots": 1,
            "after": 0,
        }
        sub_name = str(row.get("subleague_name") or "").strip()
        if sub_name:
            rule["subleague_name"] = sub_name
        rules.append(rule)

    names = [str(name).strip() for name in (subleague_names or []) if str(name).strip()]
    if not names:
        # Infer subleague order from division rows when authoring omitted the list.
        seen: list[str] = []
        for row in normalized_divisions:
            sub_name = str(row.get("subleague_name") or "").strip()
            if sub_name and sub_name not in seen:
                seen.append(sub_name)
        names = seen

    if wildcard_spots > 0:
        if len(names) >= 2:
            # Authoring UI prefers divisible W (R1); backend always allows R2 remainder.
            splits = split_wildcard_spots_across_subleagues(
                wildcard_spots, len(names), require_even=False
            )
            for sub_name, spots in zip(names, splits):
                if spots <= 0:
                    continue
                rules.append(
                    {
                        "scope": "subleague",
                        "subleague_name": sub_name,
                        "scope_id": None,
                        "selection": "wildcard",
                        "spots": spots,
                        "after": 0,
                    }
                )
        else:
            rules.append(
                {
                    "scope": "league",
                    "scope_id": None,
                    "selection": "wildcard",
                    "spots": wildcard_spots,
                    "after": 0,
                }
            )

    order = seeding_order if seeding_order in {"league_standing", "rule_order", "division_standing"} else "rule_order"
    seeding: dict[str, Any] = {
        "order": order,
        "bracket": "standard",
    }
    # Winners-first is the default when wildcards exist; league_standing re-ranks
    # the whole field by record so a strong wildcard can outrank a weak champ.
    if order == "league_standing":
        seeding["wildcards_seeded_last"] = False
    elif wildcard_spots > 0:
        seeding["wildcards_seeded_last"] = True
    # Contiguous independent pods need invitees grouped by subleague.
    team_count = sum(int(rule.get("spots") or 0) for rule in rules)
    if league_playoff_uses_subleague_pods(len(names), team_count):
        seeding["group_by_subleague"] = True
    return {
        "rules": rules,
        "seeding": seeding,
        "division_standings_basis": division_standings_basis,
    }


def _playoff_team_count(entry_config: dict[str, Any]) -> int:
    return sum(int(rule.get("spots") or 0) for rule in (entry_config.get("rules") or []))


def _league_structure_for_playoffs(
    db: Session,
    league_id: int,
    division_names: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Load division rows (+ subleague names) and ordered subleague names for playoff authoring."""
    subleagues = list(
        db.scalars(
            select(LeagueSubLeague)
            .where(LeagueSubLeague.league_id == league_id)
            .order_by(LeagueSubLeague.id.asc())
        ).all()
    )
    sub_by_id = {sub.id: sub for sub in subleagues}
    divisions = list(
        db.scalars(
            select(LeagueDivision)
            .where(LeagueDivision.league_id == league_id)
            .order_by(LeagueDivision.subleague_id.asc(), LeagueDivision.id.asc())
        ).all()
    )
    if division_names:
        # Preserve caller order when Create League passes names from the payload.
        wanted = [str(name).strip() for name in division_names if str(name).strip()]
        by_name: dict[str, list[LeagueDivision]] = {}
        for division in divisions:
            by_name.setdefault(division.name, []).append(division)
        ordered: list[LeagueDivision] = []
        used_ids: set[int] = set()
        for name in wanted:
            candidates = by_name.get(name) or []
            for division in candidates:
                if division.id in used_ids:
                    continue
                ordered.append(division)
                used_ids.add(division.id)
                break
        divisions = ordered or divisions

    division_rows = [
        {
            "name": division.name,
            "subleague_name": (sub_by_id[division.subleague_id].name if division.subleague_id in sub_by_id else None),
        }
        for division in divisions
    ]
    subleague_names = [sub.name for sub in subleagues]
    return division_rows, subleague_names


def _build_league_playoff_stages(
    *,
    team_count: int,
    series_length: int,
    avoid_divisional: bool,
    encourage_divisional: bool,
    pod_count: int | None,
) -> list[dict[str, Any]]:
    """Build one-stage (mixed) or two-stage (subleague pods → Final 2/4) playoff stages."""
    if pod_count in {2, 4}:
        teams_per_bracket = team_count // pod_count
        pod_config = league_playoff_bracket_config(
            team_count=team_count,
            avoid_divisional_matchups=avoid_divisional,
            encourage_divisional_matchups=encourage_divisional,
            games_per_round=series_length,
            independent_bracket_count=pod_count,
            teams_per_bracket=teams_per_bracket,
            opening_seed_allocation="contiguous",
            reseed_each_round=False,
        )
        finals_name = "Final 2" if pod_count == 2 else "Final 4"
        finals_config = league_playoff_bracket_config(
            team_count=pod_count,
            avoid_divisional_matchups=False,
            encourage_divisional_matchups=False,
            games_per_round=series_length,
        )
        return [
            {
                "stage_number": 1,
                "name": "Subleague Playoffs",
                "format": "single_elim",
                "config": pod_config,
                "advancement_rules": [winners_rule(spots=pod_count, to_stage=2)],
            },
            {
                "stage_number": 2,
                "name": finals_name,
                "format": "single_elim",
                "config": finals_config,
            },
        ]

    stage_config = league_playoff_bracket_config(
        team_count=team_count,
        avoid_divisional_matchups=avoid_divisional,
        encourage_divisional_matchups=encourage_divisional,
        games_per_round=series_length,
    )
    return [
        {
            "stage_number": 1,
            "name": "Playoffs",
            "format": "single_elim",
            "config": stage_config,
        }
    ]


def _build_league_playoff_configs(
    db: Session,
    league: League,
    playoff: dict[str, Any],
    division_names: list[str],
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    """
    Map create/edit playoff payload → resolved entry_config + stage payloads.

    Returns (entry_config, stages, series_length).
    """
    if not playoff.get("enabled"):
        raise ValueError("Playoff payload requires enabled=true.")

    mode = str(playoff.get("mode") or "top_n").strip()
    series_length = int(playoff.get("series_length") or playoff.get("games_per_round") or 7)
    if series_length not in {1, 3, 5, 7}:
        raise ValueError("Playoff series_length must be 1, 3, 5, or 7.")

    avoid_divisional = bool(playoff.get("avoid_divisional_matchups", False))
    encourage_divisional = bool(playoff.get("encourage_divisional_matchups", False))
    if avoid_divisional:
        encourage_divisional = False

    seeding_order = _normalize_playoff_seeding_order(playoff)
    division_rows, subleague_names = _league_structure_for_playoffs(
        db, league.id, division_names=division_names or None
    )
    subleague_count = len(subleague_names)

    if mode == "top_n":
        spots = int(playoff.get("top_n") or playoff.get("spots") or 4)
        if spots not in {2, 4, 8}:
            raise ValueError("Playoff top_n must be 2, 4, or 8.")
        entry_config = single_division_entry_config(spots=spots)
        if seeding_order == "league_standing":
            entry_config = {
                **entry_config,
                "seeding": {
                    **dict(entry_config.get("seeding") or {}),
                    "order": "league_standing",
                    "wildcards_seeded_last": False,
                },
            }
        pod_count = None
    elif mode == "division_winners_wildcards":
        if not division_rows:
            raise ValueError("Division-winner playoffs require at least one division.")
        wildcard_spots = int(playoff.get("wildcard_spots") or 0)
        if wildcard_spots < 0:
            raise ValueError("wildcard_spots cannot be negative.")
        division_standings_basis = str(
            playoff.get("division_standings_basis") or "overall"
        ).strip()
        if division_standings_basis not in {"overall", "division_games"}:
            raise ValueError(
                "division_standings_basis must be 'overall' or 'division_games'."
            )
        # Hierarchy default: prefer same-division early pairings unless avoid is set.
        if subleague_count >= 2 and not avoid_divisional and not encourage_divisional:
            encourage_divisional = True
        entry_config = _division_winners_wildcards_entry_config(
            division_rows,
            wildcard_spots=wildcard_spots,
            seeding_order=seeding_order,
            subleague_names=subleague_names,
            division_standings_basis=division_standings_basis,
        )
        team_count_preview = _playoff_team_count(entry_config)
        pod_count = _subleague_pod_count(subleague_count, team_count_preview)
        if pod_count is not None:
            # Equal invitees per subleague required for contiguous pods.
            per_sub = {
                name: sum(
                    1
                    for row in division_rows
                    if row.get("subleague_name") == name
                )
                for name in subleague_names
            }
            # Use the same R1/R2 split as entry rules (R2 when W is not divisible by S).
            splits = split_wildcard_spots_across_subleagues(
                wildcard_spots, subleague_count, require_even=False
            )
            for name, spots in zip(subleague_names, splits):
                per_sub[name] = per_sub.get(name, 0) + spots
            expected = team_count_preview // pod_count
            if any(count != expected for count in per_sub.values()):
                raise ValueError(
                    "Playoffs with 2 or 4 subleagues need the same number of invitees "
                    f"per subleague (expected {expected} each). Adjust divisions or "
                    "wildcard spots so each subleague fills its own bracket pod."
                )
            seeding = dict(entry_config.get("seeding") or {})
            seeding["group_by_subleague"] = True
            if encourage_divisional:
                seeding["encourage_divisional_matchups"] = True
            entry_config["seeding"] = seeding
    else:
        raise ValueError("Playoff mode must be 'top_n' or 'division_winners_wildcards'.")

    team_count = _playoff_team_count(entry_config)
    if not _is_power_of_two(team_count):
        raise ValueError(
            f"Playoff field size must be a power of two (got {team_count}). "
            "Adjust top_n or wildcard_spots so winners + wildcards total 2, 4, or 8."
        )

    # Lazy import avoids circular import with postseason_seed → creation.
    from backend.postseason_seed import resolve_entry_config_division_names

    resolved_entry = resolve_entry_config_division_names(db, league.id, entry_config)

    from backend.sim.tiebreaker_criteria import normalize_tiebreakers

    authored = normalize_tiebreakers(playoff.get("tiebreakers"))
    if authored is not None:
        resolved_entry["tiebreakers"] = authored

    stages = _build_league_playoff_stages(
        team_count=team_count,
        series_length=series_length,
        avoid_divisional=avoid_divisional,
        encourage_divisional=encourage_divisional,
        pod_count=pod_count if mode == "division_winners_wildcards" else None,
    )
    return resolved_entry, stages, series_length


def find_league_playoff_tournament(db: Session, league_id: int) -> Tournament | None:
    """Return the league's Postseason I playoff tournament (prefer recurring, then newest)."""
    tournaments = list(
        db.scalars(
            select(Tournament)
            .where(
                Tournament.league_id == league_id,
                Tournament.type.in_(("postseason_i", "postseason")),
            )
            .order_by(Tournament.season.desc(), Tournament.id.desc())
        ).all()
    )
    if not tournaments:
        return None
    for tournament in tournaments:
        if tournament.is_recurring:
            return tournament
    return tournaments[0]


def playoff_summary_from_tournament(db: Session, tournament: Tournament | None) -> dict[str, Any]:
    """Serialize a league playoff tournament into Create-League-shaped playoff config."""
    if tournament is None or not tournament.is_recurring:
        return {"enabled": False}

    entry_config = tournament.entry_config or {}
    rules = list(entry_config.get("rules") or [])
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number.asc())
    )
    stage_config = (stage.config if stage is not None else None) or {}
    rounds = list(stage_config.get("rounds") or [])
    if rounds:
        series_length = int(
            rounds[0].get("games")
            or stage_config.get("games_per_round")
            or stage_config.get("default_games")
            or 7
        )
    else:
        series_length = int(
            stage_config.get("games_per_round") or stage_config.get("default_games") or 7
        )

    division_rules = [rule for rule in rules if rule.get("scope") == "division"]
    wildcard_rules = [rule for rule in rules if rule.get("selection") == "wildcard"]
    league_top = [
        rule
        for rule in rules
        if rule.get("scope") == "league" and rule.get("selection") == "top_n"
    ]

    seeding = dict(entry_config.get("seeding") or {})
    entry_order = str(seeding.get("order") or "rule_order").strip()
    # UI uses winners_first vs league_standing; entry_config stores rule_order / league_standing.
    summary_seeding_order = "league_standing" if entry_order == "league_standing" else "winners_first"
    summary: dict[str, Any] = {
        "enabled": True,
        "series_length": series_length,
        "avoid_divisional_matchups": bool(stage_config.get("avoid_divisional_matchups")),
        "encourage_divisional_matchups": bool(stage_config.get("encourage_divisional_matchups")),
        "seeding_order": summary_seeding_order,
        "tournament_id": tournament.id,
        "division_standings_basis": entry_config.get("division_standings_basis", "overall"),
    }

    authored = entry_config.get("tiebreakers")
    if isinstance(authored, list) and authored:
        summary["tiebreakers"] = authored

    if division_rules:
        summary["mode"] = "division_winners_wildcards"
        summary["wildcard_spots"] = sum(int(rule.get("spots") or 0) for rule in wildcard_rules)
    elif league_top:
        summary["mode"] = "top_n"
        summary["top_n"] = int(league_top[0].get("spots") or 4)
    else:
        # Fallback: treat total spots as top_n when rules are unexpected.
        summary["mode"] = "top_n"
        summary["top_n"] = _playoff_team_count(entry_config) or 4

    return summary


def league_playoff_summary(db: Session, league_id: int) -> dict[str, Any]:
    """Create-parity playoff summary for GET league / Edit League hydrate."""
    from backend.berth_recipes import league_gac_table_berth_summary

    return playoff_summary_from_tournament(db, find_league_playoff_tournament(db, league_id)) | {
        "gac_berth": league_gac_table_berth_summary(db, league_id),
    }


def apply_league_playoff_config(
    db: Session,
    league: League,
    playoff: dict[str, Any],
    *,
    division_names: list[str] | None = None,
) -> Tournament | None:
    """
    Create, update, or disable the league's recurring Postseason I playoff tournament.

    ``playoff.enabled=false`` turns off recurrence on the existing playoff tournament
    (historical editions remain). ``enabled=true`` creates or rewrites create-parity config.
    """
    existing = find_league_playoff_tournament(db, league.id)

    if not playoff.get("enabled"):
        if existing is not None:
            existing.is_recurring = False
            existing.recurrence_years = None
            db.flush()
        gac_berth = playoff.get("gac_berth")
        if gac_berth is not None:
            from backend.berth_recipes import apply_league_gac_table_berth

            apply_league_gac_table_berth(db, league, gac_berth)
        return existing

    names = division_names
    if names is None:
        names = list(
            db.scalars(
                select(LeagueDivision.name)
                .where(LeagueDivision.league_id == league.id)
                .order_by(LeagueDivision.id.asc())
            ).all()
        )

    entry_config, stages, _series_length = _build_league_playoff_configs(
        db, league, playoff, names
    )
    season_state = db.get(CurrentSeasonState, 1)
    season = int(playoff.get("season") or (season_state.season if season_state else 2000))
    abbr = (league.abbreviation or "LG").upper()
    playoff_abbr = f"{abbr}P"[:8]
    tournament_payload = {
        "name": f"{abbr} Playoffs",
        "abbreviation": playoff_abbr,
        "type": "postseason_i",
        "team_source": TournamentTeamSource.CLUB,
        "phase": "postseason_i",
        "league_id": league.id,
        "season": season if existing is None else existing.season,
        "is_recurring": True,
        "recurrence_years": 1,
        "entry_config": entry_config,
        "stages": stages,
    }

    if existing is None:
        created = create_tournament_from_payload(db, tournament_payload)
    else:
        created = update_tournament_from_payload(db, existing.id, tournament_payload)
    gac_berth = playoff.get("gac_berth")
    if gac_berth is not None:
        from backend.berth_recipes import apply_league_gac_table_berth

        apply_league_gac_table_berth(db, league, gac_berth)
    return created


def _create_league_playoff_tournament(
    db: Session,
    league: League,
    playoff: dict[str, Any],
    division_names: list[str],
) -> Tournament:
    """Create a recurring Postseason I tournament from create-league playoff settings."""
    created = apply_league_playoff_config(db, league, playoff, division_names=division_names)
    if created is None:
        raise ValueError("Playoff payload requires enabled=true.")
    return created


def _normalize_advancement_group(name: str | None) -> str | None:
    if not name:
        return None
    trimmed = str(name).strip()
    if not trimmed or trimmed.upper() == "ALL GROUPS":
        return None
    return trimmed


def _group_id_for_stage(group_lookup: dict[tuple[int, str], TournamentGroup], stage_number: int, group_name: str | None) -> int | None:
    normalized = _normalize_advancement_group(group_name)
    if not normalized:
        return None
    group = group_lookup.get((stage_number, normalized))
    return group.id if group else None


def create_league_from_payload(db: Session, payload: dict[str, Any]) -> League:
    """Create a league with subleagues, divisions, teams, schedule config, and optional playoffs."""
    league_logo, primary, secondary = resolve_logo_path("leagues", payload["name"], payload.get("abbreviation"))
    prestige = payload.get("prestige")
    if prestige is None:
        prestige = resolve_league_prestige_default(payload.get("abbreviation"), payload.get("name"))
    region = _validate_league_region(payload.get("region"), db=db)
    league_type = _normalize_league_type(payload.get("type"))
    # SIM-293: omitted rule fields copy the world pack. Explicit keys overlay it.
    rules = league_rules_from_create_payload(db, payload)
    league = League(
        name=payload["name"],
        abbreviation=payload["abbreviation"],
        region=region,
        type=league_type,
        level=payload.get("level", "None"),
        prestige=clamp_prestige(prestige),
        logo_path=payload.get("logo_path") or league_logo,
        color_primary=payload.get("color_primary") or primary,
        color_secondary=payload.get("color_secondary") or secondary,
        max_teams_per_division=payload.get("max_teams_per_division", 8),
        **pack_to_dict(rules),
    )
    db.add(league)
    db.flush()

    schedule = payload.get("schedule", {})
    db.add(
        LeagueScheduleConfig(
            league_id=league.id,
            config_type=schedule.get("config_type", "total_games"),
            total_games=schedule.get("total_games"),
            games_vs_division=schedule.get("games_vs_division"),
            games_vs_same_subleague=schedule.get("games_vs_same_subleague"),
            games_vs_other_subleague=schedule.get("games_vs_other_subleague"),
        )
    )

    subleague_lookup: dict[str, LeagueSubLeague] = {}
    division_lookup: dict[tuple[str, str], LeagueDivision] = {}

    structure_fallback = str(payload.get("abbreviation") or payload.get("name") or "").strip()
    subleagues = payload.get("subleagues") or [
        {"name": structure_fallback, "divisions": [{"name": structure_fallback}]}
    ]
    for subleague_payload in subleagues:
        subleague_name = str(subleague_payload.get("name") or "").strip() or structure_fallback
        subleague = LeagueSubLeague(league_id=league.id, name=subleague_name)
        db.add(subleague)
        db.flush()
        subleague_lookup[subleague.name] = subleague
        divisions = subleague_payload.get("divisions") or [{"name": structure_fallback}]
        for division_payload in divisions:
            division_name = str(division_payload.get("name") or "").strip() or structure_fallback
            division = LeagueDivision(league_id=league.id, subleague_id=subleague.id, name=division_name)
            db.add(division)
            db.flush()
            division_lookup[(subleague.name, division.name)] = division

    default_placement = next(iter(division_lookup), (structure_fallback, structure_fallback))
    # SIM-532: stamp debut to the live season so yearly-report club codes never fill
    # phantom pre-first-year columns for mid-world authored leagues.
    season_state = db.get(CurrentSeasonState, 1)
    debut_season = int(season_state.season) if season_state is not None else 2000
    for team_payload in payload.get("teams", []):
        # Blank clone placeholders stay in the draft until the commissioner names them.
        if not _complete_team_payload(team_payload):
            continue
        team_logo, team_primary, team_secondary = resolve_logo_path("teams", team_payload["name"], team_payload.get("nick_name"))
        team_sub = str(team_payload.get("subleague") or "").strip() or default_placement[0]
        team_div = str(team_payload.get("division") or "").strip() or default_placement[1]
        division = division_lookup.get((team_sub, team_div)) or division_lookup[default_placement]
        db.add(
            Team(
                name=team_payload["name"],
                nick_name=team_payload["nick_name"],
                abbreviation=team_payload["abbreviation"],
                league_id=league.id,
                subleague_id=division.subleague_id,
                division_id=division.id,
                country=team_payload["country"],
                city=team_payload.get("city") or team_payload["name"],
                debut_season=debut_season,
                logo_path=team_payload.get("logo_path") or team_logo,
                color_primary=team_payload.get("color_primary") or team_primary,
                color_secondary=team_payload.get("color_secondary") or team_secondary,
            )
        )

    db.flush()
    from backend.team_ballpark import bind_club_team_ballparks

    bind_club_team_ballparks(db)
    apply_relegation_rules_from_payload(
        db,
        league,
        list(payload.get("relegation_rules") or []),
        division_lookup=division_lookup,
        default_placement=default_placement,
    )

    playoff = payload.get("playoff")
    if isinstance(playoff, dict) and playoff.get("enabled"):
        division_names = [division.name for division in division_lookup.values()]
        _create_league_playoff_tournament(db, league, playoff, division_names)
    elif isinstance(playoff, dict) and playoff.get("gac_berth") is not None:
        from backend.berth_recipes import apply_league_gac_table_berth

        apply_league_gac_table_berth(db, league, playoff.get("gac_berth"))

    db.flush()

    # Build the current-season club schedule immediately so API-created leagues
    # match seed behavior (teams added later also regenerate on Edit League).
    team_count = int(db.scalar(select(func.count(Team.id)).where(Team.league_id == league.id)) or 0)
    if team_count >= 2:
        season_state = db.get(CurrentSeasonState, 1)
        if season_state is not None:
            from backend.sim.schedule import regenerate_league_schedule_for_season

            regenerate_league_schedule_for_season(db, league.id, int(season_state.season))

    # SIM-19: immediately reflect new clubs/domestic leagues as Poor/Bad milestones
    # so Nations shows 1s/2s without waiting for a full season cycle.
    try:
        from backend.bq_auto_adjust import run_bq_auto_adjust

        season_state = db.get(CurrentSeasonState, 1)
        as_of = int(season_state.season) if season_state is not None else 2000
        run_bq_auto_adjust(db, as_of_season=as_of)
    except Exception:
        pass
    return league


LEAGUE_SOURCED_TYPES = ("postseason", "postseason_i", "postseason_ii")
SINGLE_LEAGUE_SOURCED_TYPES = ("postseason", "postseason_i")
REMOVED_TOURNAMENT_TYPES = frozenset({"showcase"})


def _normalize_tournament_type(tournament_type: str | None) -> str | None:
    if tournament_type in REMOVED_TOURNAMENT_TYPES:
        raise ValueError("Showcase tournaments were removed.")
    if tournament_type == "postseason":
        return "postseason_i"
    return tournament_type


def _normalize_tournament_phase(phase: str | None) -> str | None:
    if phase == "playoffs":
        return "postseason_i"
    return phase


def _looks_like_gac_tournament(payload: dict[str, Any]) -> bool:
    """True when payload is (or was mis-authored as) the Global Assembly of Champions."""
    tournament_type = _normalize_tournament_type(payload.get("type"))
    phase = _normalize_tournament_phase(payload.get("phase"))
    abbr = str(payload.get("abbreviation") or "").strip().upper()
    name = str(payload.get("name") or "").strip().lower()
    if tournament_type == "gac" or abbr == "GAC":
        return True
    if name == "global assembly of champions":
        return True
    # Plain: common authoring bug — type/phase swapped (postseason_ii + gac).
    if tournament_type == "postseason_ii" and phase == "gac":
        return True
    return False


def _normalize_gac_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Force seeded GAC shape: type=gac, phase=postseason_ii, berths-only (no entry_config)."""
    if not _looks_like_gac_tournament(payload):
        return payload
    normalized = dict(payload)
    normalized["type"] = "gac"
    normalized["league_id"] = None
    normalized["entry_config"] = None
    normalized["abbreviation"] = "GAC"
    return normalized


def repair_gac_abbreviation(db: Session) -> bool:
    """Force type=gac editions back to abbreviation GAC and rename Stage 0."""
    from backend.sim.berth_backfill import QUALIFYING_TIEBREAKER_STAGE_NUMBER, qualifying_tiebreaker_stage_name

    changed = False
    tournaments = list(db.scalars(select(Tournament).where(Tournament.type == "gac")).all())
    for tournament in tournaments:
        if (tournament.abbreviation or "").strip().upper() != "GAC":
            tournament.abbreviation = "GAC"
            changed = True
        expected = qualifying_tiebreaker_stage_name(tournament)
        for stage in db.scalars(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == QUALIFYING_TIEBREAKER_STAGE_NUMBER,
            )
        ).all():
            if (stage.name or "") != expected:
                stage.name = expected
                changed = True
    return changed


WWF_TOURNAMENT_ABBR = "WWF"
_LEGACY_U18_ABBR = "U18"

# SIM-449: fill empty tournament.abbreviation from known seeds / logo filename tokens.
_TOURNAMENT_ABBR_BY_NAME = {
    "world cup": "WC",
    "world baseball classic": "WBC",
    "olympics": "OLY",
    "olympic games": "OLY",
    "asia cup": "ASIA",
    "america's cup": "AMER",
    "americas cup": "AMER",
    "american cup": "AMRC",
    "the euro": "EURO",
    "the euro™": "EURO",
    "african cup of nations": "ACN",
    "worldwide fight": "WWF",
    "global assembly of champions": "GAC",
}


def abbreviation_from_tournament_logo_path(logo_path: str | None) -> str | None:
    """Pull a short abbr token from a tournament logo filename when present.

    Filenames look like ``Name_ABBR_hex_hex.png`` — walk tokens from the end,
    skip color hexes, and take the first 2–5 letter code (``wc``, ``OLY``, …).
    """
    if not logo_path:
        return None
    import re
    from pathlib import PurePosixPath

    stem = PurePosixPath(str(logo_path).replace("\\", "/")).stem
    if not stem:
        return None
    parts = [part for part in re.split(r"[_\-\s]+", stem) if part]
    for part in reversed(parts):
        token = part.strip()
        if re.fullmatch(r"[0-9a-fA-F]{3,8}", token):
            continue
        if re.fullmatch(r"[A-Za-z]{2,5}", token):
            return token.upper()
    return None


def suggested_tournament_abbreviation(tournament: Tournament) -> str | None:
    """Best-effort abbr for an empty tournament row (name map, then logo token)."""
    name_key = (tournament.name or "").strip().lower()
    if name_key in _TOURNAMENT_ABBR_BY_NAME:
        return _TOURNAMENT_ABBR_BY_NAME[name_key]
    # Strip trademark / punctuation variants ("The Euro™").
    compact = "".join(ch for ch in name_key if ch.isalnum() or ch.isspace()).strip()
    if compact in _TOURNAMENT_ABBR_BY_NAME:
        return _TOURNAMENT_ABBR_BY_NAME[compact]
    from_logo = abbreviation_from_tournament_logo_path(getattr(tournament, "logo_path", None))
    if from_logo:
        return from_logo
    return None


def repair_missing_tournament_abbreviations(db: Session) -> bool:
    """SIM-449: set blank tournament abbreviations from seed map or logo filename."""
    changed = False
    for tournament in db.scalars(select(Tournament)).all():
        if (tournament.abbreviation or "").strip():
            continue
        if (tournament.family_key or "") == "wbl":
            # Ladder rows already get XII-* from repair_wbl_abbreviations_to_xii.
            continue
        suggested = suggested_tournament_abbreviation(tournament)
        if not suggested:
            continue
        tournament.abbreviation = suggested
        changed = True
    return changed


def repair_u18_abbreviation_to_wwf(db: Session) -> bool:
    """SIM-350: U18 youth / WorldWide Fight editions store abbreviation WWF."""
    changed = False
    for tournament in db.scalars(
        select(Tournament).where(Tournament.abbreviation == _LEGACY_U18_ABBR)
    ).all():
        # GAC briefly leaked abbreviation U18; that repair owns type=gac rows.
        if (tournament.type or "").lower() == "gac":
            continue
        tournament.abbreviation = WWF_TOURNAMENT_ABBR
        changed = True
    for tournament in db.scalars(
        select(Tournament).where(
            Tournament.age_band == "u18",
            Tournament.abbreviation.isnot(None),
        )
    ).all():
        abbr = (tournament.abbreviation or "").strip().upper()
        if abbr in {_LEGACY_U18_ABBR, WWF_TOURNAMENT_ABBR}:
            if abbr != WWF_TOURNAMENT_ABBR and (tournament.type or "").lower() != "gac":
                tournament.abbreviation = WWF_TOURNAMENT_ABBR
                changed = True
    for spot in db.scalars(
        select(QualifierSpot).where(QualifierSpot.target_series_key.isnot(None))
    ).all():
        key = (spot.target_series_key or "").strip()
        if key.lower() == "abbr:u18":
            spot.target_series_key = "abbr:wwf"
            changed = True
    for recipe in db.scalars(
        select(BerthRecipe).where(BerthRecipe.target_series_key.isnot(None))
    ).all():
        key = (recipe.target_series_key or "").strip()
        if key.lower() == "abbr:u18":
            recipe.target_series_key = "abbr:wwf"
            changed = True
    return changed


def _ensure_playoff_berths_for_gac(db: Session, gac: Tournament) -> None:
    """Wire tournament_winner + league_at_large berths from each postseason_i in the season."""
    from backend.postseason_seed import _ensure_gac_qualifier_spots, repair_duplicate_qualifier_spots

    playoffs = list(
        db.scalars(
            select(Tournament).where(
                and_(
                    Tournament.season == gac.season,
                    Tournament.type.in_(("postseason_i", "postseason")),
                )
            )
        ).all()
    )
    default_qualifiers = [
        {"qualifier_type": "tournament_winner", "spots": 1},
        {"qualifier_type": "league_at_large", "spots": 1},
    ]
    for playoff in playoffs:
        _ensure_gac_qualifier_spots(
            db,
            gac,
            playoff,
            default_qualifiers,
            start_season=int(gac.season),
        )
    from backend.berth_recipes import sync_league_table_gac_berths_onto_gac

    sync_league_table_gac_berths_onto_gac(db, gac)
    repair_duplicate_qualifier_spots(db)


def _locked_team_source(tournament_type: str | None) -> str | None:
    if tournament_type in {"international", "wbl"}:
        return TournamentTeamSource.NATIONAL
    return TournamentTeamSource.CLUB


def _normalize_team_source(payload: dict[str, Any], tournament_type: str | None) -> str:
    locked = _locked_team_source(tournament_type)
    if locked is not None:
        return locked
    explicit = payload.get("team_source")
    if explicit in {TournamentTeamSource.CLUB, TournamentTeamSource.NATIONAL}:
        return explicit
    if tournament_type == "national":
        return TournamentTeamSource.NATIONAL
    return TournamentTeamSource.CLUB


def _entry_config_team_count(entry_config: dict[str, Any] | None) -> int:
    if not entry_config:
        return 0
    return sum(int(rule.get("spots") or 0) for rule in (entry_config.get("rules") or []))


def _normalize_club_postseason_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Align Create Tournament Postseason I/II payloads with seeded league playoffs.

    - Expand series length into rounds / matchups so Bo7 is honored by the sim
    - Sync stage team_count from entry_config spots when missing or too small
    - Preserve entry seeds + wildcards_seeded_last like Create League playoffs
    """
    tournament_type = _normalize_tournament_type(payload.get("type"))
    if tournament_type not in {"postseason_i", "postseason", "postseason_ii"}:
        return payload
    if _normalize_team_source(payload, tournament_type) != TournamentTeamSource.CLUB:
        return payload

    normalized = dict(payload)
    entry_config = copy.deepcopy(normalized.get("entry_config") or {})
    rules = list(entry_config.get("rules") or [])
    if rules:
        seeding = dict(entry_config.get("seeding") or {})
        has_wildcards = any(rule.get("selection") == "wildcard" for rule in rules)
        seeding.setdefault("order", "rule_order")
        # League-standing order allows wildcards above winners — do not force winners-first.
        if (
            has_wildcards
            and "wildcards_seeded_last" not in seeding
            and seeding.get("order") != "league_standing"
        ):
            seeding["wildcards_seeded_last"] = True
        seeding.setdefault("bracket", "standard")
        entry_config["seeding"] = seeding
        if normalized.get("league_id") is not None and not entry_config.get("league_ids"):
            entry_config["league_ids"] = [int(normalized["league_id"])]
        normalized["entry_config"] = entry_config

    field_size = _entry_config_team_count(entry_config)
    stages = []
    for stage_payload in normalized.get("stages") or []:
        stage = dict(stage_payload)
        fmt = str(stage.get("format") or "")
        config = dict(stage.get("config") or {})
        if fmt in {"single_elim", "double_elim", "triple_elim"}:
            authored_count = int(config.get("team_count") or 0)
            stage_number = int(stage.get("stage_number") or 1)
            # Inflate placeholder/missing counts on the opening stage only.
            # Later stages (Final 2/4 after subleague pods) keep their authored size.
            if field_size >= 2 and authored_count < 2:
                config["team_count"] = field_size
            elif (
                field_size >= 2
                and stage_number <= 1
                and 2 <= authored_count < field_size
            ):
                config["team_count"] = field_size
            series = int(
                config.get("default_games")
                or config.get("games_per_round")
                or ((config.get("rounds") or [{}])[0].get("games") if config.get("rounds") else 0)
                or 7
            )
            if series not in {1, 3, 5, 7}:
                series = 7
            config["default_games"] = series
            team_count = int(config.get("team_count") or field_size or 0)
            if team_count >= 2 and not config.get("rounds"):
                round_count = int(math.log2(team_count)) if (team_count & (team_count - 1) == 0) else max(
                    1, int(math.ceil(math.log2(max(2, team_count))))
                )
                config["rounds"] = [{"round": round_number, "games": series} for round_number in range(1, round_count + 1)]
            seeding = dict(config.get("seeding") or {})
            seeding.setdefault("initial", "preserve_entry_seeds")
            # Create default is off; never overwrite an explicit False from the client.
            seeding.setdefault("reseed_each_round", False)
            seeding.setdefault("reseed_metric", "entry_seed")
            config["seeding"] = seeding
            # Stale bye counts from team_count=1 must not ship on create.
            play_in_byes = int(config.get("play_in_byes") or 0)
            field = int(config.get("team_count") or field_size or 0)
            if play_in_byes > 0 and (play_in_byes >= field or field - play_in_byes < 2):
                config.pop("play_in_byes", None)
        elif fmt == "best_of_series":
            series = int(
                ((config.get("matchups") or [{}])[0].get("games") if config.get("matchups") else 0)
                or config.get("default_games")
                or ((config.get("rounds") or [{}])[0].get("games") if config.get("rounds") else 0)
                or 7
            )
            if series not in {1, 3, 5, 7}:
                series = 7
            config["matchups"] = [{"games": series}]
            config["default_games"] = series
        stage["config"] = config
        stages.append(stage)
    if stages:
        normalized["stages"] = stages
    return normalized


def create_tournament_from_payload(db: Session, payload: dict[str, Any]) -> Tournament:
    """Create a tournament with stages, groups, advancement rules, and qualifier spots."""
    payload = _normalize_gac_payload(payload)
    payload = _normalize_club_postseason_payload(payload)
    tournament_type = _normalize_tournament_type(payload.get("type"))
    league_id = payload.get("league_id")
    phase = _normalize_tournament_phase(payload.get("phase")) if payload.get("phase") else ""
    team_source = _normalize_team_source(payload, tournament_type)

    if tournament_type == "postseason_i" and league_id is None:
        raise ValueError("Postseason I tournaments require a league_id.")

    entry_config = payload.get("entry_config")
    if tournament_type == "gac":
        entry_config = None
        league_id = None
    elif team_source == TournamentTeamSource.CLUB and tournament_type == "postseason_ii":
        league_ids = (entry_config or {}).get("league_ids") or []
        if not league_ids:
            raise ValueError("Postseason II tournaments require entry_config.league_ids.")
        league_id = None
    elif team_source == TournamentTeamSource.CLUB:
        # Multi-league cups: primary league_id is unused; field comes from league_ids.
        league_ids = (entry_config or {}).get("league_ids") or []
        if len(league_ids) > 1:
            league_id = None

    is_recurring, recurrence_years = resolve_create_recurrence(payload, tournament_type)

    tournament_logo, _, _ = resolve_logo_path("tournaments", payload["name"], payload.get("abbreviation"))

    tournament = Tournament(
        name=payload["name"],
        abbreviation="GAC" if tournament_type == "gac" else payload.get("abbreviation"),
        type=tournament_type or payload["type"],
        team_source=team_source,
        season=payload["season"],
        phase=phase or "",
        league_id=league_id,
        entry_config=entry_config,
        logo_path=payload.get("logo_path") or tournament_logo,
        status=payload.get("status", "upcoming"),
        stage_count=len(payload.get("stages", [])),
        is_recurring=is_recurring,
        recurrence_years=recurrence_years if is_recurring else None,
        host_cities=payload.get("host_cities"),
        host_city_rotation=payload.get("host_city_rotation"),
        prestige=clamp_prestige(
            payload.get("prestige")
            if payload.get("prestige") is not None
            else resolve_tournament_prestige_default(payload.get("name"), payload.get("abbreviation"))
        ),
        legacy_awarded=False,
        rule_pack=tournament_rule_pack_from_payload(payload)
        if "rule_pack" in payload or payload.get("rule_pack_preset")
        else None,
        family_key=(str(payload.get("family_key")).strip() or None) if payload.get("family_key") else None,
        family_tier=int(payload["family_tier"]) if payload.get("family_tier") not in (None, "") else None,
    )
    db.add(tournament)
    db.flush()
    from backend.sim.youth_tournaments import apply_age_band_from_payload

    apply_age_band_from_payload(db, tournament, payload)
    apply_host_payload(db, tournament, payload)

    stage_lookup: dict[int, TournamentStage] = {}
    group_lookup: dict[tuple[int, str], TournamentGroup] = {}
    for stage_number, stage_payload in enumerate(payload.get("stages", []), start=1):
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=stage_payload.get("stage_number", stage_number),
            name=stage_payload["name"],
            format=stage_payload["format"],
            config=stage_payload.get("config", {}),
            status=stage_payload.get("status", "pending"),
            current_bracket_round=stage_payload.get("current_bracket_round"),
        )
        db.add(stage)
        db.flush()
        stage_lookup[stage.stage_number] = stage
        for group_payload in stage_payload.get("groups", []):
            group = TournamentGroup(stage_id=stage.id, name=group_payload["name"])
            db.add(group)
            db.flush()
            group_lookup[(stage.stage_number, group.name)] = group

    for stage_payload in payload.get("stages", []):
        from_stage = stage_lookup[stage_payload.get("stage_number")]
        for advancement in stage_payload.get("advancement_rules", []):
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=from_stage.id,
                    to_stage_id=stage_lookup[advancement["to_stage"]].id,
                    from_group_id=_group_id_for_stage(group_lookup, from_stage.stage_number, advancement.get("from_group")),
                    to_group_id=_group_id_for_stage(group_lookup, advancement["to_stage"], advancement.get("to_group")),
                    qualifier_type=advancement["qualifier_type"],
                    spots=advancement["spots"],
                )
            )

    qualifier_rows = payload.get("qualifier_spots") or payload.get("gac_qualifier_spots") or []
    for qualifier in qualifier_rows:
        for target_season, target_tournament_id, target_series_key in expand_qualifier_destinations(
            db, source=tournament, qualifier=qualifier
        ):
            db.add(
                QualifierSpot(
                    target_season=target_season,
                    target_tournament_id=target_tournament_id,
                    target_series_key=target_series_key,
                    source_tournament_id=tournament.id,
                    source_league_id=source_league_id_for_qualifier(tournament, qualifier),
                    qualifier_type=qualifier["qualifier_type"],
                    spots=qualifier["spots"],
                    notes=qualifier.get("notes"),
                    status="pending",
                    source_stage_number=qualifier.get("source_stage_number"),
                    fill_state="pending",
                )
            )
    db.flush()
    if "berth_recipes" in payload:
        from backend.berth_recipes import sync_berth_recipes

        sync_berth_recipes(db, tournament, payload.get("berth_recipes") or [])
    bind_pending_qualifier_spots(db, tournament)
    if tournament.type == "gac":
        _ensure_playoff_berths_for_gac(db, tournament)
        db.flush()
        bind_pending_qualifier_spots(db, tournament)
    from backend.sim.season_schedule import place_tournament_on_schedule

    place_tournament_on_schedule(db, tournament, insert_after=payload.get("insert_after_schedule_id"))
    return tournament


def _delete_omitted_stage_groups(
    db: Session,
    stage_lookup: dict[int, TournamentStage],
    desired_group_names: dict[int, set[str]],
) -> None:
    """Drop groups the editor removed. Sync used to only insert, so leftovers stuck."""
    for stage_number, stage in stage_lookup.items():
        desired = desired_group_names.get(stage_number, set())
        leftovers = [
            group
            for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
            if group.name not in desired
        ]
        if not leftovers:
            continue
        leftover_ids = [group.id for group in leftovers]
        db.query(TournamentEntry).filter(TournamentEntry.group_id.in_(leftover_ids)).update(
            {TournamentEntry.group_id: None},
            synchronize_session=False,
        )
        db.query(TournamentGame).filter(TournamentGame.group_id.in_(leftover_ids)).update(
            {TournamentGame.group_id: None},
            synchronize_session=False,
        )
        for group in leftovers:
            db.delete(group)
    db.flush()


# Park stage_number here during a reorder so uq_stage_number_per_tournament
# does not fire while two rows briefly want the same 1..n value.
_STAGE_NUMBER_TEMP_BASE = 1_000_000


def _incoming_stage_id(value: Any) -> int | None:
    """Persisted stage id from an editor payload. Client-only string ids are ignored."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        parsed = int(value)
        return parsed if parsed > 0 else None
    return None


def _delete_omitted_tournament_stages(db: Session, stages: list[TournamentStage]) -> None:
    """Remove stage rows the editor dropped so a later 1..n assign cannot collide."""
    if not stages:
        return
    stage_ids = [stage.id for stage in stages if stage.id is not None]
    if not stage_ids:
        return
    db.query(TournamentAdvancementRule).filter(
        or_(
            TournamentAdvancementRule.from_stage_id.in_(stage_ids),
            TournamentAdvancementRule.to_stage_id.in_(stage_ids),
        )
    ).delete(synchronize_session=False)
    for stage in stages:
        db.delete(stage)
    db.flush()


def _sync_tournament_stages(db: Session, tournament: Tournament, stages_payload: list[dict[str, Any]]) -> None:
    if not stages_payload:
        return

    existing_stages = list(tournament.stages)
    existing_by_id = {stage.id: stage for stage in existing_stages}
    existing_by_number = {stage.stage_number: stage for stage in existing_stages}
    claimed_ids: set[int] = set()
    resolved: list[tuple[TournamentStage, int, dict[str, Any]]] = []
    saw_persisted_id = False

    for index, stage_payload in enumerate(stages_payload, start=1):
        stage_number = int(stage_payload.get("stage_number") or index)
        incoming_id = _incoming_stage_id(stage_payload.get("id"))
        stage: TournamentStage | None = None
        if incoming_id is not None:
            stage = existing_by_id.get(incoming_id)
            if stage is not None:
                saw_persisted_id = True
        else:
            stage = existing_by_number.get(stage_number)
        if stage is not None and stage.id in claimed_ids:
            stage = None
        if stage is None:
            stage = TournamentStage(
                tournament_id=tournament.id,
                stage_number=_STAGE_NUMBER_TEMP_BASE + index,
                name=stage_payload["name"],
                format=stage_payload["format"],
                config=stage_payload.get("config") or {},
                status=stage_payload.get("status", "pending"),
                current_bracket_round=stage_payload.get("current_bracket_round"),
            )
            db.add(stage)
        else:
            claimed_ids.add(stage.id)
        resolved.append((stage, stage_number, stage_payload))

    if saw_persisted_id:
        omitted = [stage for stage in existing_stages if stage.id not in claimed_ids]
        _delete_omitted_tournament_stages(db, omitted)

    # Pass 1: move every touched row off 1..n, then pass 2 writes the final sequence.
    for offset, (stage, _stage_number, _payload) in enumerate(resolved, start=1):
        stage.stage_number = _STAGE_NUMBER_TEMP_BASE + offset
    db.flush()

    stage_lookup: dict[int, TournamentStage] = {}
    group_lookup: dict[tuple[int, str], TournamentGroup] = {}
    desired_group_names: dict[int, set[str]] = {}

    for stage, stage_number, stage_payload in resolved:
        stage.stage_number = stage_number
        stage.name = stage_payload["name"]
        stage.format = stage_payload["format"]
        stage.config = stage_payload.get("config") or {}
        if "status" in stage_payload:
            stage.status = stage_payload["status"]
        if "current_bracket_round" in stage_payload:
            stage.current_bracket_round = stage_payload.get("current_bracket_round")
        stage_lookup[stage_number] = stage
    db.flush()

    for stage, stage_number, stage_payload in resolved:
        existing_groups = {
            group.name: group
            for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
        }
        desired_names: set[str] = set()
        for group_payload in stage_payload.get("groups", []):
            group_name = group_payload["name"]
            if not group_name:
                continue
            desired_names.add(group_name)
            group = existing_groups.get(group_name)
            if group is None:
                group = TournamentGroup(stage_id=stage.id, name=group_name)
                db.add(group)
                db.flush()
            group_lookup[(stage_number, group_name)] = group
        desired_group_names[stage_number] = desired_names

    tournament.stage_count = len(stage_lookup)

    stage_ids = [stage.id for stage in stage_lookup.values()]
    if stage_ids:
        for rule in db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id.in_(stage_ids))
        ).all():
            db.delete(rule)
        db.flush()

    _delete_omitted_stage_groups(db, stage_lookup, desired_group_names)

    for stage_payload in stages_payload:
        stage_number = int(stage_payload.get("stage_number") or 0)
        from_stage = stage_lookup.get(stage_number)
        if from_stage is None:
            continue
        for advancement in stage_payload.get("advancement_rules", []):
            to_stage_number = int(advancement["to_stage"])
            to_stage = stage_lookup.get(to_stage_number)
            if to_stage is None:
                continue
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=from_stage.id,
                    to_stage_id=to_stage.id,
                    from_group_id=_group_id_for_stage(group_lookup, from_stage.stage_number, advancement.get("from_group")),
                    to_group_id=_group_id_for_stage(group_lookup, to_stage_number, advancement.get("to_group")),
                    qualifier_type=advancement["qualifier_type"],
                    spots=int(advancement.get("spots", 1)),
                )
            )
    db.flush()


def _parse_incoming_spot_id(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sync_qualifier_spots(db: Session, tournament: Tournament, spots_payload: list[dict[str, Any]]) -> None:
    if spots_payload is None:
        return

    existing = list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id == tournament.id,
                QualifierSpot.recipe_id.is_(None),
            )
        ).all()
    )
    desired_rows: list[dict[str, Any]] = []
    for qualifier in spots_payload:
        incoming_id = _parse_incoming_spot_id(qualifier.get("id"))
        destinations = expand_qualifier_destinations(db, source=tournament, qualifier=qualifier)
        for index, (target_season, resolved_target_id, target_series_key) in enumerate(destinations):
            desired_rows.append(
                {
                    "incoming_id": incoming_id if index == 0 else None,
                    "target_season": int(target_season),
                    "target_tournament_id": resolved_target_id,
                    "target_series_key": target_series_key,
                    "qualifier_type": qualifier["qualifier_type"],
                    "spots": int(qualifier.get("spots", 1)),
                    "notes": qualifier.get("notes"),
                    "source_league_id": source_league_id_for_qualifier(tournament, qualifier),
                    "source_stage_number": qualifier.get("source_stage_number"),
                }
            )

    def existing_key(spot: QualifierSpot) -> tuple:
        return (
            intended_series_key(db, spot) or normalize_series_key(getattr(spot, "target_series_key", None)),
            spot.qualifier_type,
            int(spot.target_season),
        )

    def desired_key(row: dict[str, Any]) -> tuple:
        return (
            normalize_series_key(row["target_series_key"]),
            row["qualifier_type"],
            int(row["target_season"]),
        )

    unmatched_existing = list(existing)
    matches: list[tuple[QualifierSpot, dict[str, Any]]] = []
    remaining_desired: list[dict[str, Any]] = []
    for row in desired_rows:
        key = desired_key(row)
        found = next((spot for spot in unmatched_existing if existing_key(spot) == key), None)
        if found is not None:
            unmatched_existing.remove(found)
            matches.append((found, row))
        else:
            remaining_desired.append(row)

    still_desired: list[dict[str, Any]] = []
    existing_by_id = {spot.id: spot for spot in unmatched_existing}
    for row in remaining_desired:
        spot = existing_by_id.get(row["incoming_id"]) if row["incoming_id"] else None
        if spot is not None:
            unmatched_existing.remove(spot)
            existing_by_id.pop(spot.id, None)
            matches.append((spot, row))
        else:
            still_desired.append(row)

    leftover: list[dict[str, Any]] = []
    for row in still_desired:
        series_key = normalize_series_key(row["target_series_key"])
        found = next(
            (
                spot
                for spot in unmatched_existing
                if existing_key(spot)[0] == series_key and existing_key(spot)[1] == row["qualifier_type"]
            ),
            None,
        )
        if found is not None:
            unmatched_existing.remove(found)
            matches.append((found, row))
        else:
            leftover.append(row)

    for spot, row in matches:
        spot.qualifier_type = row["qualifier_type"]
        spot.spots = row["spots"]
        spot.notes = row["notes"]
        spot.target_season = row["target_season"]
        spot.target_series_key = row["target_series_key"]
        spot.target_tournament_id = row["target_tournament_id"]
        if spot.source_league_id is None and row.get("source_league_id") is not None:
            spot.source_league_id = row["source_league_id"]
        if row.get("source_stage_number") is not None:
            spot.source_stage_number = row["source_stage_number"]

    for row in leftover:
        db.add(
            QualifierSpot(
                target_season=row["target_season"],
                target_tournament_id=row["target_tournament_id"],
                target_series_key=row["target_series_key"],
                source_tournament_id=tournament.id,
                source_league_id=row.get("source_league_id"),
                qualifier_type=row["qualifier_type"],
                spots=row["spots"],
                notes=row["notes"],
                status="pending",
                source_stage_number=row.get("source_stage_number"),
                fill_state="pending",
            )
        )

    for spot in unmatched_existing:
        if spot.assigned_team_id is None:
            db.delete(spot)
    db.flush()


def update_tournament_from_payload(db: Session, tournament_id: int, payload: dict[str, Any]) -> Tournament:
    """Update tournament metadata and sync stages/qualifier spots from payload."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise LookupError("Tournament not found.")

    # Merge identity fields so GAC detection works when PATCH only sends partial keys.
    identity = {
        "name": payload.get("name", tournament.name),
        "type": payload.get("type", tournament.type),
        "phase": payload.get("phase", tournament.phase),
        "abbreviation": payload.get("abbreviation", tournament.abbreviation),
        "entry_config": payload.get("entry_config", tournament.entry_config),
        "league_id": payload.get("league_id", tournament.league_id),
    }
    gac_normalized = _normalize_gac_payload(identity)
    if gac_normalized.get("type") == "gac":
        payload = {
            **payload,
            "type": "gac",
            "league_id": None,
            "entry_config": None,
            "abbreviation": gac_normalized.get("abbreviation") or "GAC",
        }

    # Normalize only when authoring is rewriting stages/entry (preserve live sim keys otherwise).
    if "stages" in payload or "entry_config" in payload:
        merged = {
            "type": payload.get("type", tournament.type),
            "team_source": payload.get("team_source", tournament.team_source),
            "league_id": payload.get("league_id", tournament.league_id),
            "entry_config": payload.get("entry_config", tournament.entry_config),
            "stages": payload.get("stages", []),
        }
        normalized = _normalize_club_postseason_payload(merged)
        if "entry_config" in payload:
            payload = {**payload, "entry_config": normalized.get("entry_config")}
        if "stages" in payload:
            payload = {**payload, "stages": normalized.get("stages", payload.get("stages"))}

    tournament_type = _normalize_tournament_type(payload.get("type", tournament.type))
    phase = _normalize_tournament_phase(payload.get("phase", tournament.phase))
    team_source = _normalize_team_source(payload, tournament_type)

    name = payload.get("name", tournament.name)
    season = payload.get("season", tournament.season)
    league_id = payload.get("league_id", tournament.league_id) if "league_id" in payload else tournament.league_id
    entry_config = payload.get("entry_config", tournament.entry_config) if "entry_config" in payload else tournament.entry_config
    is_recurring = payload.get("is_recurring", tournament.is_recurring)
    recurrence_years = (
        payload.get("recurrence_years", tournament.recurrence_years)
        if "recurrence_years" in payload
        else tournament.recurrence_years
    )

    if not name:
        raise ValueError("Tournament name is required.")
    if season is None:
        raise ValueError("Tournament season is required.")
    if is_recurring and not recurrence_years:
        raise ValueError("Recurring tournaments require recurrence_years.")

    if tournament_type == "postseason_i" and league_id is None:
        raise ValueError("Postseason I tournaments require a league_id.")

    if tournament_type == "gac":
        entry_config = None
        league_id = None
    elif team_source == TournamentTeamSource.CLUB and tournament_type == "postseason_ii":
        league_ids = (entry_config or {}).get("league_ids") or []
        if not league_ids:
            raise ValueError("Postseason II tournaments require entry_config.league_ids.")
        league_id = None
    elif team_source == TournamentTeamSource.CLUB:
        league_ids = (entry_config or {}).get("league_ids") or []
        if len(league_ids) > 1:
            league_id = None

    tournament.name = name
    tournament.type = tournament_type or payload.get("type", tournament.type)
    tournament.team_source = team_source
    tournament.season = season
    if "phase" in payload:
        tournament.phase = phase or ""
    tournament.league_id = league_id
    if tournament_type == "gac" or "entry_config" in payload:
        tournament.entry_config = entry_config
    if "logo_path" in payload:
        tournament.logo_path = payload.get("logo_path")
    if "status" in payload:
        tournament.status = payload.get("status", tournament.status)
    tournament.is_recurring = is_recurring
    tournament.recurrence_years = recurrence_years if is_recurring else None
    if "prestige" in payload and payload.get("prestige") is not None:
        tournament.prestige = clamp_prestige(payload.get("prestige"))
    if "rule_pack" in payload or payload.get("rule_pack_preset"):
        tournament.rule_pack = tournament_rule_pack_from_payload(payload)
    if tournament_type == "gac":
        tournament.abbreviation = "GAC"
    elif "abbreviation" in payload:
        tournament.abbreviation = payload.get("abbreviation") or tournament.abbreviation
    if "family_key" in payload:
        raw_family = payload.get("family_key")
        tournament.family_key = str(raw_family).strip() or None if raw_family else None
    if "family_tier" in payload:
        raw_tier = payload.get("family_tier")
        tournament.family_tier = int(raw_tier) if raw_tier not in (None, "") else None
    if "host_cities" in payload:
        tournament.host_cities = payload.get("host_cities")
    if "host_city_rotation" in payload:
        tournament.host_city_rotation = payload.get("host_city_rotation")
    from backend.sim.youth_tournaments import apply_age_band_from_payload

    apply_age_band_from_payload(db, tournament, payload)
    apply_host_payload(db, tournament, payload)

    if "stages" in payload:
        db.refresh(tournament, attribute_names=["stages"])
        _sync_tournament_stages(db, tournament, payload.get("stages") or [])
    if "qualifier_spots" in payload or "gac_qualifier_spots" in payload:
        spots = payload.get("qualifier_spots")
        if spots is None:
            spots = payload.get("gac_qualifier_spots")
        _sync_qualifier_spots(db, tournament, spots or [])
    if "berth_recipes" in payload:
        from backend.berth_recipes import sync_berth_recipes

        sync_berth_recipes(db, tournament, payload.get("berth_recipes") or [])

    db.flush()
    # SIM-408: mid-tournament team edits are allowed (UI warns). Apply authored
    # team lists onto live stage entries even after finals exist.
    if payload.get("apply_live_team_edits", True) and (
        "entry_config" in payload or "stages" in payload
    ):
        apply_mid_tournament_team_edits(db, tournament, payload)
    bind_pending_qualifier_spots(db, tournament)
    if tournament.type == "gac":
        _ensure_playoff_berths_for_gac(db, tournament)
        db.flush()
        bind_pending_qualifier_spots(db, tournament)
    if "insert_after_schedule_id" in payload:
        from backend.sim.season_schedule import place_tournament_on_schedule

        place_tournament_on_schedule(db, tournament, insert_after=payload.get("insert_after_schedule_id"))
    return tournament


def _team_ids_from_group_pins(config: dict[str, Any] | None) -> list[int]:
    """Ordered unique team ids from config.groups[].team_ids."""
    ids: list[int] = []
    seen: set[int] = set()
    for group in list((config or {}).get("groups") or []):
        if not isinstance(group, dict):
            continue
        for raw in group.get("team_ids") or []:
            try:
                team_id = int(raw)
            except (TypeError, ValueError):
                continue
            if team_id in seen:
                continue
            seen.add(team_id)
            ids.append(team_id)
    return ids


def _clear_stage_schedule(db: Session, stage: TournamentStage) -> None:
    """Delete games for a stage and strip runtime bracket/pool state."""
    tournament_games = list(
        db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
    )
    game_ids = {tg.game_id for tg in tournament_games if tg.game_id is not None}
    for tg in tournament_games:
        db.delete(tg)
    db.flush()
    if game_ids:
        purge_games(db, game_ids)
    cleaned = strip_stage_runtime_config(stage.config)
    stage.config = cleaned
    flag_modified(stage, "config")
    stage.current_bracket_round = None
    if stage.status in {"in_progress", "complete", "active"}:
        stage.status = "pending"
    db.flush()


def _replace_stage_entries(
    db: Session,
    tournament: Tournament,
    stage: TournamentStage,
    team_ids: list[int],
    *,
    group_pins: dict[int, str] | None = None,
) -> None:
    """Replace live TournamentEntry rows for one stage with the given field."""
    for entry in list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    ):
        db.delete(entry)
    db.flush()

    group_lookup: dict[str, TournamentGroup] = {
        group.name: group
        for group in db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)
        ).all()
    }
    pins = group_pins or {}
    for seed, team_id in enumerate(team_ids, start=1):
        group_id = None
        group_name = pins.get(team_id)
        if group_name:
            group = group_lookup.get(group_name)
            if group is None:
                group = TournamentGroup(stage_id=stage.id, name=group_name)
                db.add(group)
                db.flush()
                group_lookup[group_name] = group
            group_id = group.id
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group_id,
                team_id=team_id,
                seed=seed,
                status="active",
            )
        )
    db.flush()


def apply_mid_tournament_team_edits(
    db: Session, tournament: Tournament, payload: dict[str, Any]
) -> bool:
    """Apply authored team lists onto live stage entries while a tournament is live.

    - Stage 1: ``entry_config.team_ids`` when present
    - Any stage: ``config.groups[].team_ids`` pins
    Clears that stage's schedule so the new field can be re-initialized.
    Returns True when any stage field changed.
    """
    changed = False
    stages = list(
        db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        ).all()
    )
    if not stages:
        return False

    entry_config = tournament.entry_config if isinstance(tournament.entry_config, dict) else {}
    manual_ids: list[int] = []
    for raw in entry_config.get("team_ids") or []:
        try:
            manual_ids.append(int(raw))
        except (TypeError, ValueError):
            continue

    stages_payload_by_number: dict[int, dict[str, Any]] = {}
    for stage_payload in payload.get("stages") or []:
        try:
            number = int(stage_payload.get("stage_number") or 0)
        except (TypeError, ValueError):
            continue
        if number > 0:
            stages_payload_by_number[number] = stage_payload

    for stage in stages:
        desired: list[int] = []
        pins: dict[int, str] = {}
        stage_payload = stages_payload_by_number.get(int(stage.stage_number))
        config = dict(stage.config or {})
        if stage_payload and isinstance(stage_payload.get("config"), dict):
            config = dict(stage_payload.get("config") or config)

        for group in list(config.get("groups") or []):
            if not isinstance(group, dict):
                continue
            name = str(group.get("name") or "").strip()
            for raw in group.get("team_ids") or []:
                try:
                    team_id = int(raw)
                except (TypeError, ValueError):
                    continue
                if name:
                    pins[team_id] = name
                if team_id not in desired:
                    desired.append(team_id)

        if not desired and int(stage.stage_number) == 1 and manual_ids:
            desired = list(manual_ids)

        if not desired:
            continue

        current = [
            int(entry.team_id)
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
            ).all()
            if entry.team_id is not None
        ]
        if current == desired:
            # Still re-pin groups when membership matches but pins differ.
            if not pins:
                continue
            mismatched_pin = False
            group_by_id = {
                group.id: group.name
                for group in db.scalars(
                    select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)
                ).all()
            }
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
            ):
                want = pins.get(int(entry.team_id))
                have = group_by_id.get(entry.group_id) if entry.group_id else None
                if want and want != have:
                    mismatched_pin = True
                    break
            if not mismatched_pin:
                continue

        _clear_stage_schedule(db, stage)
        _replace_stage_entries(db, tournament, stage, desired, group_pins=pins or None)
        if tournament.status in {"upcoming", "complete"}:
            tournament.status = "in_progress"
        changed = True

    if changed:
        db.flush()
    return changed


def import_league_from_csv_text(db: Session, csv_text: str) -> League:
    """Parse multi-section CSV and create a league from it."""
    sections = _split_csv_sections(csv_text)
    league_info = next(csv.DictReader(io.StringIO(sections[0])))
    structure_rows = list(csv.DictReader(io.StringIO(sections[1])))
    team_rows = list(csv.DictReader(io.StringIO(sections[2])))
    relegation_rows = list(csv.DictReader(io.StringIO(sections[3]))) if len(sections) > 3 else []

    subleagues: dict[str, list[str]] = {}
    for row in structure_rows:
        subleagues.setdefault(row["subleague_name"], []).append(row["division_name"])

    payload = {
        "name": league_info["league_name"],
        "abbreviation": league_info["abbreviation"],
        "region": league_info["region"],
        "type": league_info["type"],
        "level": league_info.get("level") or "None",
        "uses_dh": league_info["uses_dh"].lower() == "true",
        "schedule": {
            "config_type": "total_games" if league_info["schedule_type"] == "total_games" else "by_opponent_class",
            "total_games": int(league_info["total_games"]) if league_info.get("total_games") else None,
            "games_vs_division": int(league_info["games_vs_div"]) if league_info.get("games_vs_div") else None,
            "games_vs_same_subleague": int(league_info["games_vs_subleague"]) if league_info.get("games_vs_subleague") else None,
            "games_vs_other_subleague": int(league_info["games_vs_other"]) if league_info.get("games_vs_other") else None,
        },
        "subleagues": [
            {"name": name, "divisions": [{"name": division} for division in divisions]}
            for name, divisions in subleagues.items()
        ],
        "teams": [
            {
                "name": row["team_name"],
                "nick_name": row["nick_name"],
                "abbreviation": row["abbreviation"],
                "subleague": row["subleague"],
                "division": row["division"],
                "country": row["country"],
                "logo_path": row.get("logo_file") or None,
                "color_primary": f"#{row['color1']}" if row.get("color1") else None,
                "color_secondary": f"#{row['color2']}" if row.get("color2") else None,
            }
            for row in team_rows
        ],
        "relegation_rules": [
            {
                "from_subleague": row["relegation_from_division"].split("|")[0],
                "from_division": row["relegation_from_division"].split("|")[1],
                "to_league_name": row["relegation_to_league"],
                "to_subleague": "Main",
                "to_division": row["relegation_to_division"],
                "spots": int(row["spots"]),
                "rule_type": row["rule_type"],
            }
            for row in relegation_rows
        ],
    }
    return create_league_from_payload(db, payload)


def import_tournament_from_csv_text(db: Session, csv_text: str) -> Tournament:
    """Parse multi-section CSV and create a tournament from it."""
    sections = _split_csv_sections(csv_text)
    tournament_info = next(csv.DictReader(io.StringIO(sections[0])))
    stage_rows = list(csv.DictReader(io.StringIO(sections[1])))
    advancement_rows = list(csv.DictReader(io.StringIO(sections[2]))) if len(sections) > 2 else []
    qualifier_rows = list(csv.DictReader(io.StringIO(sections[3]))) if len(sections) > 3 else []

    stages: list[dict[str, Any]] = []
    for row in stage_rows:
        stage_number = int(row["stage_number"])
        stages.append(
            {
                "stage_number": stage_number,
                "name": row["stage_name"],
                "format": row["format"],
                "config": json.loads(row["config_json"]) if row.get("config_json") else {},
                "groups": [],
                "advancement_rules": [],
            }
        )

    stage_lookup = {stage["stage_number"]: stage for stage in stages}
    for row in advancement_rows:
        stage_lookup[int(row["stage"])]["advancement_rules"].append(
            {
                "from_group": _normalize_advancement_group(row.get("from_group")),
                "qualifier_type": row["qualifier_type"],
                "spots": int(row["spots"]),
                "to_stage": int(row["to_stage"]),
                "to_group": _normalize_advancement_group(row.get("to_group")),
            }
        )

    payload = {
        "name": tournament_info["tournament_name"],
        "type": tournament_info["type"],
        "team_source": tournament_info.get("team_source"),
        "season": int(tournament_info.get("season") or 2026),
        "phase": tournament_info.get("phase") or "",
        "age_band": (tournament_info.get("age_band") or "").strip() or None,
        "stages": stages,
        "league_id": int(tournament_info["league_id"]) if tournament_info.get("league_id") else None,
        "entry_config": json.loads(tournament_info["entry_config_json"]) if tournament_info.get("entry_config_json") else None,
        "qualifier_spots": [
            {
                "target_tournament_id": int(row["target_tournament_id"]) if row.get("target_tournament_id") else None,
                "target_season": int(row["target_season"]) if row.get("target_season") else int(tournament_info.get("season") or 2026),
                "target_series_key": (row.get("target_series_key") or "").strip() or None,
                "qualifier_type": row.get("qualifier_type") or row.get("gac_qualifier_type"),
                "spots": int(row["spots"]),
                "notes": row.get("notes"),
            }
            for row in qualifier_rows
        ],
    }
    # Plain: omit blank cadence fields so Postseason I create defaults can apply.
    raw_recurring = str(tournament_info.get("is_recurring") or "").strip()
    if raw_recurring:
        payload["is_recurring"] = raw_recurring.lower() == "true"
    raw_years = str(tournament_info.get("recurrence_years") or "").strip()
    if raw_years:
        payload["recurrence_years"] = int(raw_years)
    return create_tournament_from_payload(db, payload)


def _split_csv_sections(csv_text: str) -> list[str]:
    sections: list[list[str]] = [[]]
    for raw_line in csv_text.splitlines():
        if raw_line.strip():
            sections[-1].append(raw_line)
        elif sections[-1]:
            sections.append([])
    return ["\n".join(section) for section in sections if section]


_PURGE_GAMES_CHUNK = 500


def purge_games(db: Session, game_ids: set[int] | list[int]) -> None:
    """Delete games and FK dependents (tournament links, logs, box scores, milestones)."""
    ids = sorted({int(game_id) for game_id in game_ids if game_id is not None})
    if not ids:
        return
    for start in range(0, len(ids), _PURGE_GAMES_CHUNK):
        chunk = ids[start : start + _PURGE_GAMES_CHUNK]
        db.query(TournamentGame).filter(TournamentGame.game_id.in_(chunk)).delete(
            synchronize_session=False
        )
        db.query(GameLog).filter(GameLog.game_id.in_(chunk)).delete(synchronize_session=False)
        db.query(GamePlayArchive).filter(GamePlayArchive.game_id.in_(chunk)).delete(
            synchronize_session=False
        )
        db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id.in_(chunk)).delete(
            synchronize_session=False
        )
        # Nullable FK — clear before Game delete (same pattern as showcase purge).
        db.query(PlayerMilestone).filter(PlayerMilestone.game_id.in_(chunk)).update(
            {PlayerMilestone.game_id: None},
            synchronize_session=False,
        )
        db.query(Game).filter(Game.id.in_(chunk)).delete(synchronize_session=False)


def restart_tournament(db: Session, tournament_id: int) -> Tournament:
    """Wipe live edition progress; keep shell, stage configs, groups, stage-1 field/seeds.

    Purges tournament games, strips format runtime keys (series_wins / me_state /
    pool ranks / etc.), resets stage-1 entries to active, deletes later-stage
    entries (re-derived on next advance), clears champion/almanac/stats side
    effects, and unfills outbound berth assignments while keeping spot rows and
    berth recipes.
    """
    from backend.berth_recipes import FILL_PENDING

    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise LookupError("Tournament not found.")

    # Fallback for saves created before tournament-start checkpoints existed:
    # rewind the visible clock to the edition year and beginning of the calendar.
    state = db.get(CurrentSeasonState, 1)
    if state is not None:
        state.season = tournament.season
        state.phase_day = 1
        state.season_progress_day = 0
        state.current_date = date(tournament.season, 1, 1)
        state.paused_for_review = False
        from backend.sim.season_schedule import ensure_season_schedule

        rows = ensure_season_schedule(db, tournament.season, bind=False)
        target = next(
            (
                row for row in rows
                if (row.tournament_id == tournament.id)
                or (tournament.family_key and row.family_key == tournament.family_key)
            ),
            None,
        )
        if target is not None:
            state.current_schedule_id = target.id
            state.current_phase = (
                "gac" if target.kind == "gac"
                else "postseason_i" if target.kind == "playoffs"
                else "event"
            )
            for row in rows:
                if row.schedule_index < target.schedule_index:
                    row.status = "complete"
                elif row.id == target.id:
                    row.status = "in_progress"
                elif row.status != "complete":
                    row.status = "pending"

    stages = list(
        db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number)
        ).all()
    )
    stage_ids = [stage.id for stage in stages]

    game_ids: set[int] = set()
    if stage_ids:
        game_ids.update(
            db.scalars(
                select(TournamentGame.game_id).where(TournamentGame.stage_id.in_(stage_ids))
            ).all()
        )
    game_ids.update(
        db.scalars(select(Game.id).where(Game.tournament_id == tournament_id)).all()
    )
    purge_games(db, game_ids)

    for stage in stages:
        cleaned = strip_stage_runtime_config(stage.config)
        stage.config = cleaned
        flag_modified(stage, "config")
        stage.status = "pending"
        stage.current_bracket_round = None

        if stage.stage_number == 1:
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
            ).all():
                entry.status = "active"
        else:
            db.query(TournamentEntry).filter(TournamentEntry.stage_id == stage.id).delete(
                synchronize_session=False
            )

    for spot in db.scalars(
        select(QualifierSpot).where(QualifierSpot.source_tournament_id == tournament_id)
    ).all():
        spot.assigned_team_id = None
        spot.status = "pending"
        spot.fill_state = FILL_PENDING

    db.query(TournamentAlmanac).filter(TournamentAlmanac.tournament_id == tournament_id).delete(
        synchronize_session=False
    )
    db.query(PlayerTournamentStats).filter(
        PlayerTournamentStats.tournament_id == tournament_id
    ).delete(synchronize_session=False)
    db.query(SeasonAward).filter(SeasonAward.tournament_id == tournament_id).delete(
        synchronize_session=False
    )

    tournament.status = "upcoming"
    tournament.legacy_awarded = False
    tournament.youth_stock_applied = False
    db.flush()
    return tournament


def delete_tournament(db: Session, tournament_id: int) -> None:
    """Remove a tournament and all dependent rows (stages, entries, games links)."""
    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        raise LookupError("Tournament not found.")

    stage_ids = list(
        db.scalars(select(TournamentStage.id).where(TournamentStage.tournament_id == tournament_id)).all()
    )
    if stage_ids:
        db.query(TournamentAdvancementRule).filter(
            (TournamentAdvancementRule.from_stage_id.in_(stage_ids))
            | (TournamentAdvancementRule.to_stage_id.in_(stage_ids))
        ).delete(synchronize_session=False)

    game_ids = set(
        db.scalars(
            select(TournamentGame.game_id)
            .join(TournamentStage, TournamentGame.stage_id == TournamentStage.id)
            .where(TournamentStage.tournament_id == tournament_id)
        ).all()
    )
    game_ids.update(
        db.scalars(select(Game.id).where(Game.tournament_id == tournament_id)).all()
    )

    db.query(QualifierSpot).filter(
        (QualifierSpot.source_tournament_id == tournament_id)
        | (QualifierSpot.target_tournament_id == tournament_id)
    ).delete(synchronize_session=False)
    from backend.models import BerthRecipe

    db.query(BerthRecipe).filter(BerthRecipe.source_tournament_id == tournament_id).delete(
        synchronize_session=False
    )

    if stage_ids:
        db.query(TournamentGame).filter(TournamentGame.stage_id.in_(stage_ids)).delete(synchronize_session=False)
        db.query(TournamentEntry).filter(TournamentEntry.stage_id.in_(stage_ids)).delete(synchronize_session=False)
        db.query(TournamentGroup).filter(TournamentGroup.stage_id.in_(stage_ids)).delete(synchronize_session=False)
        db.query(TournamentStage).filter(TournamentStage.id.in_(stage_ids)).delete(synchronize_session=False)

    db.query(YouthRosterSlot).filter(YouthRosterSlot.tournament_id == tournament_id).delete(
        synchronize_session=False
    )
    purge_games(db, game_ids)
    schedule_rows = list(
        db.scalars(select(SeasonSchedule).where(SeasonSchedule.tournament_id == tournament_id)).all()
    )
    if schedule_rows:
        doomed = {row.id for row in schedule_rows}
        state = db.get(CurrentSeasonState, 1)
        needs_rebind = state is not None and state.current_schedule_id in doomed
        if needs_rebind and state is not None:
            state.current_schedule_id = None
        for row in schedule_rows:
            db.delete(row)
        db.flush()
        if needs_rebind and state is not None:
            from backend.sim.season_schedule import bind_pointer

            bind_pointer(db, state)
    db.flush()
    db.expire(tournament, ["stages", "entries"])
    db.delete(tournament)

