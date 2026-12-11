"""
FILE GUIDE — standings promotion/relegation zones
=================================================
Standings qualification zones derived from RelegationRule rows.

What this file does:
    Colors standings rows with promotion, relegation, playoff, and wildcard zones
    based on relegation rules. Combines zone metadata with postseason advancement
    markers (z/y/x/v/wc) for the API.

Who calls it:
    League standings API endpoints when returning division or league tables.

Key concepts:
    - RelegationRule: defines how many teams at top/bottom move or make playoffs.
    - Zone: a range of standings positions (e.g. places 1–2 = promotion).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import League, LeagueDivision, RelegationRule, Team
from backend.standings_advancement import compute_advancement_markers
from backend.team_records import resolve_season

# --- Section: Display labels ---

# Display categories map to frontend badge tones.
RULE_CATEGORIES = {
    "top_n": "promotion",
    "bottom_n": "relegation",
    "playoff": "playoff",
    "wildcard": "wildcard",
    "manual": "qualifier",
}

RULE_TYPE_LABELS = {
    "top_n": "Promotion",
    "bottom_n": "Relegation",
    "playoff": "Playoffs",
    "wildcard": "Wildcard",
    "manual": "Qualifier",
}


def _sort_teams(teams: list[Team]) -> list[Team]:
    """Sort by wins descending, then losses ascending, then name."""
    return sorted(teams, key=lambda team: (-team.wins, team.losses, team.name, team.nick_name))


def _rule_scope_key(rule: RelegationRule) -> int | str:
    return rule.from_division_id if rule.from_division_id is not None else "league"


def _teams_in_scope(teams: list[Team], scope_key: int | str) -> list[Team]:
    if scope_key == "league":
        return _sort_teams(teams)
    return _sort_teams([team for team in teams if team.division_id == scope_key])


def _destination_name(rule: RelegationRule, league_lookup: dict[int, League], division_lookup: dict[int, LeagueDivision]) -> str | None:
    league = league_lookup.get(rule.to_league_id)
    if league is None:
        return None
    division = division_lookup.get(rule.to_division_id) if rule.to_division_id else None
    if division:
        return f"{league.name} ({division.name})"
    return league.name


def _from_division_name(rule: RelegationRule, division_lookup: dict[int, LeagueDivision]) -> str | None:
    if rule.from_division_id is None:
        return None
    division = division_lookup.get(rule.from_division_id)
    return division.name if division else None


def zone_label(rule: RelegationRule, *, destination_name: str | None = None) -> str:
    """Human-readable label for a relegation/promotion zone rule."""
    base = RULE_TYPE_LABELS.get(rule.rule_type, rule.rule_type.replace("_", " ").title())
    if destination_name and rule.rule_type in {"top_n", "bottom_n"}:
        return f"{base} ({rule.spots}) → {destination_name}"
    return f"{base} ({rule.spots})"


def rule_active_for_season(rule: RelegationRule, season: int | None) -> bool:
    """True when the rule may color zones / move clubs for this season year."""
    if rule.start_season is None or season is None:
        return True
    try:
        return int(season) >= int(rule.start_season)
    except (TypeError, ValueError):
        return True


def serialize_relegation_rule(
    rule: RelegationRule,
    *,
    league_lookup: dict[int, League],
    division_lookup: dict[int, LeagueDivision],
    tournament_lookup: dict[int, object] | None = None,
    subleague_lookup: dict[int, object] | None = None,
) -> dict:
    destination_name = _destination_name(rule, league_lookup, division_lookup)
    tournament = None
    if tournament_lookup and rule.tournament_id:
        tournament = tournament_lookup.get(rule.tournament_id)
    to_division = division_lookup.get(rule.to_division_id) if rule.to_division_id else None
    to_subleague_name = None
    if to_division is not None and subleague_lookup and to_division.subleague_id in subleague_lookup:
        to_subleague_name = getattr(subleague_lookup[to_division.subleague_id], "name", None)
    return {
        "id": rule.id,
        "from_league_id": rule.from_league_id,
        "from_division_id": rule.from_division_id,
        "from_division_name": _from_division_name(rule, division_lookup),
        "to_league_id": rule.to_league_id,
        "to_league_name": league_lookup.get(rule.to_league_id).name if rule.to_league_id in league_lookup else None,
        "to_league_abbreviation": league_lookup.get(rule.to_league_id).abbreviation if rule.to_league_id in league_lookup else None,
        "to_division_id": rule.to_division_id,
        "to_division_name": to_division.name if to_division is not None else None,
        "to_subleague_name": to_subleague_name,
        "spots": rule.spots,
        "rule_type": rule.rule_type,
        "category": RULE_CATEGORIES.get(rule.rule_type, "qualifier"),
        "label": zone_label(rule, destination_name=destination_name),
        "scope": "division" if rule.from_division_id is not None else "league",
        "tournament_id": rule.tournament_id,
        "tournament_name": getattr(tournament, "name", None) if tournament is not None else None,
        "tiebreakers": list(rule.tiebreakers) if isinstance(getattr(rule, "tiebreakers", None), list) else None,
        "start_season": int(rule.start_season) if rule.start_season is not None else None,
    }


def build_qualifier_zone_definitions(rules: list[RelegationRule], teams: list[Team]) -> list[dict]:
    """Return zone thresholds for each rule, grouped by standings scope."""
    zones: list[dict] = []
    scopes: dict[int | str, list[RelegationRule]] = defaultdict(list)
    for rule in rules:
        if rule.rule_type == "manual":
            continue
        scopes[_rule_scope_key(rule)].append(rule)

    for scope_key, scope_rules in scopes.items():
        scope_teams = _teams_in_scope(teams, scope_key)
        total = len(scope_teams)
        direct_playoff_spots = sum(rule.spots for rule in scope_rules if rule.rule_type == "playoff")

        for rule in scope_rules:
            if rule.rule_type == "top_n":
                start, end = 1, rule.spots
            elif rule.rule_type == "playoff":
                start, end = 1, rule.spots
            elif rule.rule_type == "wildcard":
                start = direct_playoff_spots + 1
                end = direct_playoff_spots + rule.spots
            elif rule.rule_type == "bottom_n":
                start = max(total - rule.spots + 1, 1)
                end = total
            else:
                continue

            zones.append(
                {
                    "rule_id": rule.id,
                    "rule_type": rule.rule_type,
                    "spots": rule.spots,
                    "category": RULE_CATEGORIES.get(rule.rule_type, "qualifier"),
                    "scope": "division" if scope_key != "league" else "league",
                    "from_division_id": rule.from_division_id,
                    "start": start,
                    "end": end,
                }
            )

    return zones


def _standing_maps(teams: list[Team]) -> tuple[dict[int, int], dict[int, int]]:
    league_ranked = _sort_teams(teams)
    league_standing = {team.id: index for index, team in enumerate(league_ranked, start=1)}

    division_groups: dict[int, list[Team]] = defaultdict(list)
    for team in teams:
        if team.division_id is not None:
            division_groups[team.division_id].append(team)
    division_standing: dict[int, int] = {}
    for division_teams in division_groups.values():
        for index, team in enumerate(_sort_teams(division_teams), start=1):
            division_standing[team.id] = index

    return league_standing, division_standing


def _team_qualifications(
    team: Team,
    rules: list[RelegationRule],
    *,
    league_standing: dict[int, int],
    division_standing: dict[int, int],
    zone_by_rule: dict[int, dict],
    league_lookup: dict[int, League],
    division_lookup: dict[int, LeagueDivision],
) -> list[dict]:
    qualifications: list[dict] = []

    for rule in rules:
        if rule.rule_type == "manual":
            continue
        if rule.from_division_id is not None and rule.from_division_id != team.division_id:
            continue

        standing = division_standing.get(team.id) if rule.from_division_id is not None else league_standing.get(team.id)
        if standing is None:
            continue

        zone = zone_by_rule.get(rule.id)
        if zone is None or not (zone["start"] <= standing <= zone["end"]):
            continue

        destination_name = _destination_name(rule, league_lookup, division_lookup)
        qualifications.append(
            {
                "rule_id": rule.id,
                "rule_type": rule.rule_type,
                "spots": rule.spots,
                "category": RULE_CATEGORIES.get(rule.rule_type, "qualifier"),
                "label": zone_label(rule, destination_name=destination_name),
                "standing": standing,
                "wildcard_slot": rule.rule_type == "wildcard",
                "direct_playoff": rule.rule_type == "playoff",
            }
        )

    return qualifications


def _wildcard_group(qualifications: list[dict]) -> str | None:
    if any(item["direct_playoff"] for item in qualifications):
        return "direct_playoff"
    if any(item["wildcard_slot"] for item in qualifications):
        return "wildcard"
    return "outside_playoffs"


# Primary postseason advancement letters → live standings club-name "X".
_PRIMARY_SPOT_MARKERS = frozenset({"z", "y", "x", "v"})


def resolve_spot_marker(
    advancement_markers: list[str] | None = None,
    *,
    wildcard_group: str | None = None,
    qualifications: list[dict] | None = None,
) -> str | None:
    """
    Live-in-spot X/WC label for standings club names (SIM-369).

    Uses current postseason preview markers and/or relegation playoff/wildcard
    occupancy — not irreversible clinch math. Primary beats WC.
    """
    markers = [str(marker).lower() for marker in (advancement_markers or [])]
    if any(marker in _PRIMARY_SPOT_MARKERS for marker in markers):
        return "X"
    if "wc" in markers:
        return "WC"

    if wildcard_group == "direct_playoff":
        return "X"
    if wildcard_group == "wildcard":
        return "WC"

    quals = qualifications or []
    if any(item.get("direct_playoff") or item.get("rule_type") == "playoff" for item in quals):
        return "X"
    if any(item.get("wildcard_slot") or item.get("rule_type") == "wildcard" for item in quals):
        return "WC"
    return None


def build_standings_payload(
    db: Session,
    league: League,
    teams: list[Team],
    rules: list[RelegationRule],
    *,
    division_lookup: dict[int, LeagueDivision],
    subleague_lookup: dict,
    base_row_builder,
    season: int | None = None,
) -> list[dict]:
    """Attach standing ranks, zone metadata, and qualification flags to standings rows."""
    league_ids = {rule.to_league_id for rule in rules}
    league_ids.add(league.id)
    league_lookup = {
        row.id: row
        for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    }

    leader = teams[0] if teams else None
    season = resolve_season(db, season)
    # Plain: hide zone colors until start_season; editors still see the raw rule via API.
    active_rules = [rule for rule in rules if rule_active_for_season(rule, season)]
    advancement_by_team = compute_advancement_markers(db, league, teams, season)
    league_standing, division_standing = _standing_maps(teams)
    zone_by_rule = {
        zone["rule_id"]: zone for zone in build_qualifier_zone_definitions(active_rules, teams)
    }
    serialized_rules = {
        rule.id: serialize_relegation_rule(rule, league_lookup=league_lookup, division_lookup=division_lookup)
        for rule in active_rules
    }
    enriched_zone_definitions = []
    for zone in zone_by_rule.values():
        rule = next((row for row in active_rules if row.id == zone["rule_id"]), None)
        if rule is None:
            continue
        destination_name = _destination_name(rule, league_lookup, division_lookup)
        enriched_zone_definitions.append(
            {
                **zone,
                "label": zone_label(rule, destination_name=destination_name),
                "to_league_name": league_lookup.get(rule.to_league_id).name if rule.to_league_id in league_lookup else None,
                "from_division_name": _from_division_name(rule, division_lookup),
            }
        )

    output = []
    for team in teams:
        games_back = 0 if leader is None else round(((leader.wins - team.wins) + (team.losses - leader.losses)) / 2, 1)
        applicable_rules = [
            rule
            for rule in active_rules
            if rule.from_division_id == team.division_id or rule.from_division_id is None
        ]
        qualifications = _team_qualifications(
            team,
            applicable_rules,
            league_standing=league_standing,
            division_standing=division_standing,
            zone_by_rule=zone_by_rule,
            league_lookup=league_lookup,
            division_lookup=division_lookup,
        )
        advancement_markers = advancement_by_team.get(team.id, [])
        wildcard_group = _wildcard_group(qualifications)
        output.append(
            {
                **base_row_builder(team, games_back),
                "standing": league_standing.get(team.id),
                "division_standing": division_standing.get(team.id),
                "qualifications": qualifications,
                "wildcard_group": wildcard_group,
                # Live spot labels for club-name suffixes (— X / — WC).
                "spot_marker": resolve_spot_marker(
                    advancement_markers,
                    wildcard_group=wildcard_group,
                    qualifications=qualifications,
                ),
                "zone_rules": [serialized_rules[rule.id] for rule in applicable_rules if rule.id in serialized_rules],
                "qualifier_zones": enriched_zone_definitions,
                "advancement_markers": advancement_markers,
            }
        )
    return output


def league_has_wildcard_rules(rules: list[RelegationRule]) -> bool:
    """Return True if any rule grants wildcard playoff berths."""
    return any(rule.rule_type == "wildcard" for rule in rules)


def league_has_qualifier_rules(rules: list[RelegationRule]) -> bool:
    """Return True if any automatic qualification/relegation rules exist."""
    return any(rule.rule_type in {"top_n", "bottom_n", "playoff", "wildcard", "manual"} for rule in rules)
