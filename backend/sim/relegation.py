# =============================================================================
# FILE GUIDE — backend/sim/relegation.py
# =============================================================================
# What this file does:
#   Handles end-of-season promotion and relegation — moving teams up or down
#   between leagues or divisions based on where they finished in the standings,
#   or based on a linked relegation-playoff tournament result.
#
# In plain English:
#   At season's end, bottom teams can drop to a lower league and top teams
#   from below can move up. Playoff-type rules with a tournament attached move
#   the tournament champion instead of skipping with a warning.
#   Ranking always uses that season's game records (not live Team.wins, which
#   may already be wiped for the next year).
# =============================================================================

from __future__ import annotations

from collections import defaultdict
from time import perf_counter

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.almanac import write_league_season_almanacs_for_season
from backend.awards import publish_league_awards_for_season
from backend.milestones import detect_season_milestones_for_season
from backend.year_in_review import write_year_in_review
from backend.record_books import update_league_record_books_for_season
from backend.storylines import close_season_storylines
from backend.models import (
    Game,
    League,
    LeagueDivision,
    RelegationPlayoff,
    RelegationRule,
    Team,
    TeamSeasonHistory,
    Tournament,
)
from backend.sim_clock import EPOCH_YEAR, is_in_world_season
from backend.team_records import build_team_record_lookup, club_active_for_season
from backend.team_scope import club_team_clause
from backend.tournament_champions import tournament_champion_team


# -----------------------------------------------------------------------------
# Season-end processing
# -----------------------------------------------------------------------------


def process_season_end(
    season: int,
    db: Session,
    *,
    dry_run: bool = False,
    division_overrides: dict[int, int] | None = None,
) -> dict:
    """Apply (or preview) relegation/promotion rules and archive final standings.

    ``division_overrides`` maps team_id → destination division_id so commissioners
    can place clubs during promo/rel confirm (not a year later).
    """
    # Baseball starts at epoch 2000 — never archive a fictional prior year.
    if not is_in_world_season(season):
        return {
            "season": int(season) if season is not None else None,
            "applied_moves": [],
            "warnings": [f"Skipped season end for {season}: before world epoch {EPOCH_YEAR}"],
            "playoffs": [],
            "award_leagues": [],
            "milestone_leagues": [],
            "record_book_leagues": [],
            "year_in_review": False,
            "yearbook": False,
            "yearly_report": False,
            "storylines_closed": 0,
            "dry_run": dry_run,
            "skipped_pre_epoch": True,
        }
    overrides = {
        int(team_id): int(division_id)
        for team_id, division_id in (division_overrides or {}).items()
        if team_id is not None and division_id is not None
    }
    teams = [
        team
        for team in db.scalars(select(Team).where(club_team_clause())).all()
        if club_active_for_season(team, season)
    ]
    record_lookup = _season_record_lookup(db, teams, season)
    standings = _standings_maps(teams, record_lookup)
    standing_lookup = {
        team.id: index
        for group in standings["by_league"].values()
        for index, team in enumerate(group, start=1)
    }
    for group in standings["by_division"].values():
        for index, team in enumerate(group, start=1):
            standing_lookup.setdefault(team.id, index)

    league_names = {row.id: row.name for row in db.scalars(select(League)).all()}
    # Plain: Save each club's final record and standing before any moves happen.
    if not dry_run:
        for team in teams:
            wins, losses = record_lookup.get(team.id, (team.wins or 0, team.losses or 0))
            existing = db.scalar(
                select(TeamSeasonHistory).where(
                    and_(TeamSeasonHistory.team_id == team.id, TeamSeasonHistory.season == season)
                )
            )
            if existing is None:
                db.add(
                    TeamSeasonHistory(
                        team_id=team.id,
                        season=season,
                        league_id=team.league_id,
                        division_id=team.division_id,
                        wins=wins,
                        losses=losses,
                        final_standing=standing_lookup.get(team.id),
                        movement="stayed",
                    )
                )
            else:
                # Repair rows written earlier from wiped live W-L (0-0).
                if (existing.wins, existing.losses) == (0, 0) and (wins, losses) != (0, 0):
                    existing.wins = wins
                    existing.losses = losses
                if existing.final_standing is None:
                    existing.final_standing = standing_lookup.get(team.id)
        db.flush()

    rules = db.scalars(select(RelegationRule)).all()
    proposed_moves: dict[int, dict] = {}
    warnings: list[str] = []
    playoffs_created: list[dict] = []
    # SIM-377: never ladder clubs from a league that never finished a regular game.
    leagues_with_games = _leagues_with_finished_regular_games(db, season)
    skipped_idle_leagues: set[int] = set()
    skipped_future_rules: set[int] = set()

    for rule in rules:
        # Plain: start_season defers the ladder until that season's results are processed.
        if rule.start_season is not None and int(season) < int(rule.start_season):
            if rule.id not in skipped_future_rules:
                league_label = league_names.get(rule.from_league_id) or f"league {rule.from_league_id}"
                warnings.append(
                    f"Skipped promo/rel for {league_label}: rule starts in {int(rule.start_season)} "
                    f"(season {season} is too early)"
                )
                skipped_future_rules.add(rule.id)
            continue
        from_league_id = rule.from_league_id
        if from_league_id is not None and from_league_id not in leagues_with_games:
            if from_league_id not in skipped_idle_leagues:
                league_label = league_names.get(from_league_id) or f"league {from_league_id}"
                warnings.append(
                    f"Skipped promo/rel for {league_label}: no games played in {season}"
                )
                skipped_idle_leagues.add(from_league_id)
            continue

        # Plain: Rules can target a division or a whole league's standings list.
        if rule.from_division_id:
            candidates = list(standings["by_division"].get(rule.from_division_id, []))
        else:
            candidates = list(standings["by_league"].get(rule.from_league_id, []))
        if not candidates and rule.rule_type in {"bottom_n", "top_n"}:
            continue

        if rule.rule_type == "bottom_n":
            ordered = _rank_candidates(
                db,
                candidates,
                season=season,
                record_lookup=record_lookup,
                tiebreakers=_rule_tiebreakers(rule),
                dry_run=dry_run,
                league_id=rule.from_league_id,
            )
            selected = ordered[-rule.spots :]
            movement = "relegated"
        elif rule.rule_type == "top_n":
            ordered = _rank_candidates(
                db,
                candidates,
                season=season,
                record_lookup=record_lookup,
                tiebreakers=_rule_tiebreakers(rule),
                dry_run=dry_run,
                league_id=rule.from_league_id,
            )
            selected = ordered[: rule.spots]
            movement = "promoted"
        elif rule.rule_type == "playoff":
            playoff_result = _apply_playoff_rule(rule, season, db, candidates, warnings, dry_run=dry_run)
            if playoff_result is None:
                continue
            selected = playoff_result["selected"]
            movement = playoff_result["movement"]
            if playoff_result.get("playoff_row"):
                playoffs_created.append(playoff_result["playoff_row"])
        elif rule.rule_type in {"manual", "wildcard"}:
            if rule.rule_type == "wildcard":
                # Wildcard companion rules only color standings / feed playoff field size.
                continue
            warnings.append(
                f"Relegation rule type {rule.rule_type!r} is not auto-applied at season end yet (standings only)."
            )
            continue
        else:
            continue

        for team in selected:
            if team.id in proposed_moves:
                warnings.append(f"Team {team.name} {team.nick_name} matched multiple movement rules and was skipped.")
                proposed_moves.pop(team.id, None)
                continue
            target_division = _resolve_destination_division(db, rule)
            if target_division is None and team.id in overrides:
                override_division = db.get(LeagueDivision, overrides[team.id])
                if (
                    override_division is not None
                    and rule.to_league_id
                    and override_division.league_id == rule.to_league_id
                ):
                    target_division = override_division
                elif override_division is not None:
                    warnings.append(
                        f"{team.name} {team.nick_name}: division override {overrides[team.id]} "
                        f"is not in destination league {rule.to_league_id}."
                    )
            if target_division is None and rule.to_league_id:
                warnings.append(
                    f"{team.name} {team.nick_name} moves to league {rule.to_league_id} without a division; "
                    "assign a destination division on the offseason movement report before confirming."
                )
            proposed_moves[team.id] = {
                "team": team,
                "league_id": rule.to_league_id,
                "division_id": target_division.id if target_division else None,
                "subleague_id": (
                    target_division.subleague_id
                    if target_division is not None
                    else None
                ),
                "movement": movement,
            }

    applied: list[dict] = []
    for move in proposed_moves.values():
        team = move["team"]
        from_league_id = team.league_id
        applied.append(
            {
                "team": f"{team.name} {team.nick_name}",
                "team_id": team.id,
                "from_league_id": from_league_id,
                "to_league_id": move["league_id"],
                "from_league": league_names.get(from_league_id),
                "to_league": league_names.get(move["league_id"]),
                "to_division_id": move["division_id"],
                "movement": move["movement"],
            }
        )
        if dry_run:
            continue
        history = db.scalar(
            select(TeamSeasonHistory).where(
                and_(TeamSeasonHistory.team_id == team.id, TeamSeasonHistory.season == season)
            )
        )
        if history:
            history.movement = move["movement"]
        team.league_id = move["league_id"]
        team.division_id = move["division_id"]
        team.subleague_id = move["subleague_id"]

    award_leagues: list[int] = []
    milestone_leagues: list[int] = []
    record_book_leagues: list[int] = []
    year_in_review_written = False
    yearbook_written = False
    yearly_report_written = False
    storylines_closed = 0
    timing_ms: dict[str, float] = {}
    if not dry_run:
        db.flush()
        # Awards before almanac so the archive embeds the published honor roll.
        step = perf_counter()
        award_leagues = publish_league_awards_for_season(db, season)
        timing_ms["awards"] = round((perf_counter() - step) * 1000, 1)
        step = perf_counter()
        milestone_leagues = detect_season_milestones_for_season(db, season)
        timing_ms["milestones"] = round((perf_counter() - step) * 1000, 1)
        step = perf_counter()
        record_book_leagues = update_league_record_books_for_season(db, season)
        timing_ms["record_books"] = round((perf_counter() - step) * 1000, 1)
        step = perf_counter()
        write_league_season_almanacs_for_season(db, season)
        timing_ms["almanacs"] = round((perf_counter() - step) * 1000, 1)
        # Lazy import avoids franchise_events ↔ calendar ↔ relegation cycle (SIM-260).
        from backend.nation_profile import write_nation_season_summaries_for_season

        step = perf_counter()
        write_nation_season_summaries_for_season(db, season)
        timing_ms["nation_summaries"] = round((perf_counter() - step) * 1000, 1)
        # World year-in-review after league almanacs + record books (SIM-237).
        step = perf_counter()
        year_in_review_written = write_year_in_review(db, season) is not None
        timing_ms["year_in_review"] = round((perf_counter() - step) * 1000, 1)
        # SIM-295: freeze the world yearbook after league almanacs exist.
        from backend.yearbook import write_yearbook_snapshot

        step = perf_counter()
        yearbook_written = write_yearbook_snapshot(db, season) is not None
        timing_ms["yearbook"] = round((perf_counter() - step) * 1000, 1)
        # SIM-342: refresh the yearly report after BQ / yearbook are current.
        from backend.yearly_report import write_yearly_report

        step = perf_counter()
        yearly_report_written = write_yearly_report(db, season) is not None
        timing_ms["yearly_report"] = round((perf_counter() - step) * 1000, 1)
        # SIM-238: close multi-day arcs when the season archives.
        step = perf_counter()
        storylines_closed = close_season_storylines(db, season)
        timing_ms["storylines"] = round((perf_counter() - step) * 1000, 1)
    return {
        "season": season,
        "applied_moves": applied,
        "warnings": warnings,
        "playoffs": playoffs_created,
        "award_leagues": award_leagues,
        "milestone_leagues": milestone_leagues,
        "record_book_leagues": record_book_leagues,
        "year_in_review": year_in_review_written,
        "yearbook": yearbook_written,
        "yearly_report": yearly_report_written,
        "storylines_closed": storylines_closed,
        "timing_ms": timing_ms,
        "dry_run": dry_run,
    }


def clubs_missing_division(db: Session) -> list[dict]:
    """Club teams with a league but no division — need commissioner assignment."""
    leagues, divisions_by_league = _league_division_catalog(db)

    rows: list[dict] = []
    teams = db.scalars(
        select(Team)
        .where(club_team_clause(), Team.league_id.is_not(None), Team.division_id.is_(None))
        .order_by(Team.league_id, Team.name, Team.nick_name)
    ).all()
    for team in teams:
        league = leagues.get(team.league_id)
        rows.append(
            {
                "team_id": team.id,
                "team": f"{team.name} {team.nick_name}",
                "league_id": team.league_id,
                "league": league.name if league else None,
                "divisions": divisions_by_league.get(team.league_id or 0, []),
                "pending_move": False,
            }
        )
    return rows


def pending_division_needs_from_moves(db: Session, moves: list[dict] | None) -> list[dict]:
    """Destination-division picks needed for dry-run promo/rel moves lacking one."""
    if not moves:
        return []
    leagues, divisions_by_league = _league_division_catalog(db)
    rows: list[dict] = []
    for move in moves:
        if move.get("to_division_id"):
            continue
        league_id = move.get("to_league_id")
        if league_id is None:
            continue
        league = leagues.get(league_id)
        rows.append(
            {
                "team_id": move["team_id"],
                "team": move.get("team") or f"Team #{move['team_id']}",
                "league_id": league_id,
                "league": move.get("to_league") or (league.name if league else None),
                "divisions": divisions_by_league.get(int(league_id), []),
                "pending_move": True,
                "movement": move.get("movement"),
                "from_league_id": move.get("from_league_id"),
                "from_league": move.get("from_league"),
            }
        )
    return rows


def clubs_needing_division_assignment(db: Session, pending_moves: list[dict] | None = None) -> list[dict]:
    """Merge current orphans with pending promo/rel destinations that lack a division."""
    pending = pending_division_needs_from_moves(db, pending_moves)
    pending_ids = {row["team_id"] for row in pending}
    orphans = [row for row in clubs_missing_division(db) if row["team_id"] not in pending_ids]
    return pending + orphans


def apply_division_assignments(db: Session, assignments: dict[int, int] | None) -> list[dict]:
    """Place clubs already in a league into a division (post-move orphans)."""
    if not assignments:
        return []
    applied: list[dict] = []
    for team_id, division_id in assignments.items():
        team = db.get(Team, int(team_id))
        division = db.get(LeagueDivision, int(division_id))
        if team is None or division is None:
            continue
        if team.league_id is None or division.league_id != team.league_id:
            continue
        if team.division_id == division.id and team.subleague_id == division.subleague_id:
            continue
        team.division_id = division.id
        team.subleague_id = division.subleague_id
        applied.append(
            {
                "team_id": team.id,
                "team": f"{team.name} {team.nick_name}",
                "league_id": team.league_id,
                "division_id": division.id,
            }
        )
    return applied


def _league_division_catalog(db: Session) -> tuple[dict[int, League], dict[int, list[dict]]]:
    leagues = {row.id: row for row in db.scalars(select(League)).all()}
    divisions = db.scalars(select(LeagueDivision).order_by(LeagueDivision.id)).all()
    divisions_by_league: dict[int, list[dict]] = defaultdict(list)
    for division in divisions:
        divisions_by_league[division.league_id].append(
            {
                "id": division.id,
                "name": division.name,
                "subleague_id": division.subleague_id,
            }
        )
    return leagues, divisions_by_league


def _apply_playoff_rule(
    rule: RelegationRule,
    season: int,
    db: Session,
    candidates: list[Team],
    warnings: list[str],
    *,
    dry_run: bool = False,
) -> dict | None:
    """Resolve a playoff rule via its attached tournament champion, if ready."""
    if not rule.tournament_id:
        warnings.append(
            f"Playoff relegation rule {rule.id} has no tournament attached; "
            "create or link a tournament on Create/Edit League to apply movement."
        )
        return None

    tournament = _resolve_season_tournament(db, rule.tournament_id, season)
    if tournament is None:
        warnings.append(
            f"Playoff relegation rule {rule.id} tournament {rule.tournament_id} was not found for season {season}."
        )
        return None

    champion = tournament_champion_team(db, tournament.id)
    if champion is None:
        warnings.append(
            f"Playoff relegation rule {rule.id}: tournament {tournament.name!r} "
            f"(id={tournament.id}) has no champion yet; movement deferred."
        )
        return None

    # Record a completed playoff row for the champion path when missing.
    if dry_run:
        return {
            "selected": [champion],
            "movement": "promoted",
            "playoff_row": {
                "rule_id": rule.id,
                "season": season,
                "tournament_id": tournament.id,
                "winner_team_id": champion.id,
                "status": "complete",
            },
        }

    existing = db.scalar(
        select(RelegationPlayoff).where(
            and_(
                RelegationPlayoff.rule_id == rule.id,
                RelegationPlayoff.season == season,
                RelegationPlayoff.tournament_id == tournament.id,
            )
        )
    )
    playoff_row = None
    if existing is None:
        # Pair champion vs first other zone candidate when available (documentation row).
        opponent = next((team for team in candidates[: max(rule.spots, 1)] if team.id != champion.id), champion)
        row = RelegationPlayoff(
            rule_id=rule.id,
            season=season,
            home_team_id=champion.id,
            away_team_id=opponent.id,
            status="complete",
            winner_team_id=champion.id,
            tournament_id=tournament.id,
        )
        db.add(row)
        db.flush()
        playoff_row = {
            "id": row.id,
            "rule_id": rule.id,
            "season": season,
            "tournament_id": tournament.id,
            "winner_team_id": champion.id,
            "status": "complete",
        }
    else:
        existing.status = "complete"
        existing.winner_team_id = champion.id
        existing.tournament_id = tournament.id
        playoff_row = {
            "id": existing.id,
            "rule_id": rule.id,
            "season": season,
            "tournament_id": tournament.id,
            "winner_team_id": champion.id,
            "status": "complete",
        }

    return {
        "selected": [champion],
        "movement": "promoted",
        "playoff_row": playoff_row,
    }


def _resolve_season_tournament(db: Session, tournament_id: int, season: int) -> Tournament | None:
    """Prefer the linked tournament; if recurring editions exist for the season, use that."""
    base = db.get(Tournament, tournament_id)
    if base is None:
        return None
    if base.season == season:
        return base
    # Recurring templates may spawn same-name editions for later seasons.
    edition = db.scalar(
        select(Tournament)
        .where(
            and_(
                Tournament.season == season,
                Tournament.name == base.name,
                Tournament.league_id == base.league_id,
            )
        )
        .order_by(Tournament.id.desc())
    )
    return edition or base


# -----------------------------------------------------------------------------
# Standings grouping / ranking
# -----------------------------------------------------------------------------


def _leagues_with_finished_regular_games(db: Session, season: int) -> set[int]:
    """League ids that have ≥1 final regular-season game in ``season``."""
    rows = db.scalars(
        select(Game.league_id)
        .where(
            Game.season == season,
            Game.game_type == "regular",
            Game.status == "final",
            Game.league_id.is_not(None),
        )
        .distinct()
    ).all()
    return {int(league_id) for league_id in rows if league_id is not None}


def _season_record_lookup(db: Session, teams: list[Team], season: int) -> dict[int, tuple[int, int]]:
    """Wins/losses for ``season`` from games (preferred), else live Team columns."""
    team_ids = {team.id for team in teams}
    if not team_ids:
        return {}
    lookup = build_team_record_lookup(db, season=season, team_ids=team_ids)
    if any(lookup.get(team_id, (0, 0)) != (0, 0) for team_id in team_ids):
        return {team_id: lookup.get(team_id, (0, 0)) for team_id in team_ids}
    # Tests and mid-season worlds may only have live columns populated.
    return {team.id: (int(team.wins or 0), int(team.losses or 0)) for team in teams}


def _standings_maps(
    teams: list[Team], record_lookup: dict[int, tuple[int, int]]
) -> dict[str, dict[int, list[Team]]]:
    """Group teams by division and by league using season records (best first)."""

    def sort_key(team: Team) -> tuple:
        wins, losses = record_lookup.get(team.id, (team.wins or 0, team.losses or 0))
        return (-wins, losses, team.name or "", team.nick_name or "")

    by_division: dict[int, list[Team]] = defaultdict(list)
    by_league: dict[int, list[Team]] = defaultdict(list)
    for team in teams:
        if team.division_id is not None:
            by_division[team.division_id].append(team)
        if team.league_id is not None:
            by_league[team.league_id].append(team)

    for team_list in by_division.values():
        team_list.sort(key=sort_key)
    for team_list in by_league.values():
        team_list.sort(key=sort_key)
    return {"by_division": dict(by_division), "by_league": dict(by_league)}


def _rule_tiebreakers(rule: RelegationRule) -> list[str] | None:
    raw = getattr(rule, "tiebreakers", None)
    if not isinstance(raw, list) or not raw:
        return None
    return [str(item) for item in raw if isinstance(item, str) and item]


def _rank_candidates(
    db: Session,
    candidates: list[Team],
    *,
    season: int,
    record_lookup: dict[int, tuple[int, int]],
    tiebreakers: list[str] | None,
    dry_run: bool,
    league_id: int | None,
) -> list[Team]:
    """Best-first order for promo/rel selection."""
    if not candidates:
        return []

    # Apply season records onto team objects for shared tiebreaker helpers.
    original = {team.id: (team.wins, team.losses) for team in candidates}
    for team in candidates:
        wins, losses = record_lookup.get(team.id, (team.wins or 0, team.losses or 0))
        team.wins = wins
        team.losses = losses

    try:
        if tiebreakers:
            from backend.sim.tiebreakers import select_teams_with_tiebreakers

            # Dry-run never simulates TB games; apply only when ladder includes game.
            use_games = (not dry_run) and ("game" in tiebreakers)
            return select_teams_with_tiebreakers(
                db,
                candidates,
                len(candidates),
                season=season,
                league_id=league_id,
                tiebreakers=tiebreakers,
                use_tiebreaker_games=use_games,
                mode="table_champion",
            )
        return sorted(
            candidates,
            key=lambda team: (
                -(team.wins or 0),
                team.losses or 0,
                team.name or "",
                team.nick_name or "",
            ),
        )
    finally:
        for team in candidates:
            wins, losses = original[team.id]
            team.wins = wins
            team.losses = losses


def _resolve_destination_division(db: Session, rule: RelegationRule) -> LeagueDivision | None:
    """Prefer authored to_division_id; if missing and dest has one division, use it."""
    if rule.to_division_id:
        return db.get(LeagueDivision, rule.to_division_id)
    if not rule.to_league_id:
        return None
    divisions = db.scalars(
        select(LeagueDivision)
        .where(LeagueDivision.league_id == rule.to_league_id)
        .order_by(LeagueDivision.id)
    ).all()
    if len(divisions) == 1:
        return divisions[0]
    return None
