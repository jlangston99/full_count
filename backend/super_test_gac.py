"""
FILE GUIDE — Super Test GAC berth recipe matrix (SIM-391)
=========================================================
What this file does:
    Authors every ``berth_recipes.RECIPE_KINDS`` path toward GAC on a Super Test
    world (eight-league shell + overlays), plus a deliberate Early/Late cup
    overlap that forces chronological ``FILL_BACKFILLED`` when the same club
    clinches both.

Who calls it:
    ``world_io.ensure_builtin_templates`` after cloning/seeding ``super-test``;
    ``seed.repair_database`` / tests via ``ensure_super_test_gac_matrix``.

Coverage IDs (docs/super-test-coverage.md A3):
    G-01 champion          → STEC (Super Test Early Cup)
    G-02 finalists         → STLC (Super Test Late Cup)
    G-03 top_n_stage       → STPC Final Four
    G-04 league_playoff top_n              → STTN playoffs → GAC
    G-05 league_playoff division_wildcards → STDW playoffs → GAC
    G-06 league_table      → STTL (no playoffs) table berth
    G-07 finish_band       → STPC group stage places 3–4
    G-08 group_winners     → STPC group stage
    G-09 group_non_winners → STPC group stage
    G-10 baseline 8× winner+at-large kept from eight-league
    G-12 forced backfill   → STEC champion + STLC finalists, shared field

SIM-408:
    STPC Group Stage authors ``top_n`` spots=2 → stage 2 (Final Four).
    ``_ensure_cup`` repairs missing advancement on existing Super Test saves
    without wiping berth recipes; re-advances if Group Stage already complete.
    Also reopens ghost-complete Final Four (0 games, status complete) so the
    calendar can move forward into the SE bracket after a prior empty-stage sim.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.berth_recipes import (
    RECIPE_CHAMPION,
    RECIPE_FINALISTS,
    RECIPE_FINISH_BAND,
    RECIPE_GROUP_NON_WINNERS,
    RECIPE_GROUP_WINNERS,
    RECIPE_KINDS,
    RECIPE_LEAGUE_PLAYOFF,
    RECIPE_LEAGUE_TABLE,
    RECIPE_TOP_N_STAGE,
    apply_league_gac_table_berth,
    berth_recipe_payloads,
    sync_berth_recipes,
)
from backend.creation import create_league_from_payload, create_tournament_from_payload
from backend.models import (
    BerthRecipe,
    CurrentSeasonState,
    League,
    QualifierSpot,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    WorldMeta,
)
from backend.sim.tournament_engine import (
    _advance_stage_entries,
    initialize_stage,
    sync_qualifier_spots_for_source_tournament,
)

GAC_SERIES_KEY = "abbr:gac"

# Stable abbreviations — idempotent apply keys.
ABBR_EARLY_CUP = "STEC"
ABBR_LATE_CUP = "STLC"
ABBR_POOL_CUP = "STPC"
ABBR_TABLE_LEAGUE = "STTL"
ABBR_TOPN_LEAGUE = "STTN"
ABBR_DIVWC_LEAGUE = "STDW"
ABBR_TOPN_PLAYOFF = "STTNP"
ABBR_DIVWC_PLAYOFF = "STDWP"

# Notes stamp coverage IDs onto recipe rows for /gac-qualifiers review.
_NOTES = {
    RECIPE_CHAMPION: "G-01 Super Test Early Cup champion → GAC",
    RECIPE_FINALISTS: "G-02 Super Test Late Cup finalists → GAC (backfill with STEC)",
    RECIPE_TOP_N_STAGE: "G-03 Super Test Pool Cup top 2 from Final Four → GAC",
    RECIPE_LEAGUE_PLAYOFF: "G-04/G-05 Super Test lab league_playoff → GAC",
    RECIPE_LEAGUE_TABLE: "G-06 Super Test Table League → GAC",
    RECIPE_FINISH_BAND: "G-07 Super Test Pool Cup finish band 3–4 → GAC",
    RECIPE_GROUP_WINNERS: "G-08 Super Test Pool Cup group winners → GAC",
    RECIPE_GROUP_NON_WINNERS: "G-09 Super Test Pool Cup rest of groups → GAC",
}


def recipe_kinds_required() -> frozenset[str]:
    """Every kind Phase 5 must author toward GAC."""
    return RECIPE_KINDS


def is_super_test_world(db: Session) -> bool:
    """True when this save/template is the Super Test shell (or named as such)."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return False
    source = (getattr(meta, "source_template", None) or "").strip().lower()
    if source in {"super-test", "super_test"}:
        return True
    name = (meta.name or "").strip().lower()
    return name.startswith("super test")


def ensure_super_test_gac_matrix(db: Session, *, force: bool = False) -> bool:
    """Apply the matrix when this is a Super Test world (or ``force``)."""
    if not force and not is_super_test_world(db):
        return False
    return apply_super_test_gac_matrix(db)


def apply_super_test_gac_matrix(db: Session) -> bool:
    """Idempotently author GAC recipe coverage + forced-backfill cups. Returns True if changed."""
    season_state = db.get(CurrentSeasonState, 1)
    if season_state is None:
        return False
    season = int(season_state.season)
    gac = db.scalar(select(Tournament).where(Tournament.type == "gac", Tournament.season == season))
    if gac is None:
        return False

    changed = False
    if _expand_gac_field(db, gac, team_count=32):
        changed = True

    table_league = _ensure_table_league(db)
    if table_league is not None:
        before = league_gac_kind_present(db, table_league.id)
        apply_league_gac_table_berth(db, table_league, {"enabled": True, "spots": 1})
        if not before or not league_gac_kind_present(db, table_league.id):
            changed = True

    topn_league = _ensure_lab_league(
        db,
        name="Super Test Top-N Lab",
        abbreviation=ABBR_TOPN_LEAGUE,
        divisions=("Main",),
    )
    div_league = _ensure_lab_league(
        db,
        name="Super Test Div+WC Lab",
        abbreviation=ABBR_DIVWC_LEAGUE,
        divisions=("East", "West"),
    )

    club_ids = _club_team_ids(db, limit=8)
    if len(club_ids) < 8:
        # Fall back to lab league clubs when eight-league baseline is absent.
        club_ids = _club_team_ids(db, limit=8, league_ids=[topn_league.id, div_league.id, table_league.id])

    if _ensure_playoff_with_recipe(
        db,
        season=season,
        league=topn_league,
        name="Super Test Top-N Playoffs",
        abbreviation=ABBR_TOPN_PLAYOFF,
        recipe={
            "kind": RECIPE_LEAGUE_PLAYOFF,
            "edition": "this",
            "target_series_key": GAC_SERIES_KEY,
            "playoff_mode": "top_n",
            "top_n": 1,
            "source_league_id": topn_league.id,
            "notes": "G-04 league_playoff top_n → GAC",
        },
    ):
        changed = True

    if _ensure_playoff_with_recipe(
        db,
        season=season,
        league=div_league,
        name="Super Test Div+WC Playoffs",
        abbreviation=ABBR_DIVWC_PLAYOFF,
        recipe={
            "kind": RECIPE_LEAGUE_PLAYOFF,
            "edition": "this",
            "target_series_key": GAC_SERIES_KEY,
            "playoff_mode": "division_wildcards",
            "wildcard_spots": 0,
            "source_league_id": div_league.id,
            "notes": "G-05 league_playoff division_wildcards → GAC",
        },
    ):
        changed = True

    early_ids = club_ids[:4]
    late_ids = club_ids[:4]  # overlap with Early — G-12 conflict field
    pool_ids = club_ids[:8]

    if _ensure_cup(
        db,
        season=season,
        name="Super Test Early Cup",
        abbreviation=ABBR_EARLY_CUP,
        phase="postseason_i",
        team_ids=early_ids,
        stages=[
            {
                "stage_number": 1,
                "name": "Final",
                "format": "single_elim",
                "config": {"team_count": max(2, len(early_ids)), "seeded": True, "default_games": 1},
            }
        ],
        recipes=[
            {
                "kind": RECIPE_CHAMPION,
                "edition": "this",
                "target_series_key": GAC_SERIES_KEY,
                "source_stage_number": 1,
                "notes": _NOTES[RECIPE_CHAMPION],
            }
        ],
    ):
        changed = True

    if _ensure_cup(
        db,
        season=season,
        name="Super Test Late Cup",
        abbreviation=ABBR_LATE_CUP,
        phase="postseason_i",
        team_ids=late_ids,
        stages=[
            {
                "stage_number": 1,
                "name": "Final",
                "format": "single_elim",
                "config": {"team_count": max(2, len(late_ids)), "seeded": True, "default_games": 1},
            }
        ],
        recipes=[
            {
                "kind": RECIPE_FINALISTS,
                "edition": "this",
                "target_series_key": GAC_SERIES_KEY,
                "source_stage_number": 1,
                "notes": _NOTES[RECIPE_FINALISTS],
            }
        ],
    ):
        changed = True

    if len(pool_ids) >= 4:
        half = len(pool_ids) // 2
        group_a = pool_ids[:half]
        group_b = pool_ids[half:]
        if _ensure_cup(
            db,
            season=season,
            name="Super Test Pool Cup",
            abbreviation=ABBR_POOL_CUP,
            phase="postseason_i",
            team_ids=pool_ids,
            stages=[
                {
                    "stage_number": 1,
                    "name": "Group Stage",
                    "format": "pool_play",
                    "config": {
                        "groups": [
                            {"name": "Group A", "team_ids": group_a},
                            {"name": "Group B", "team_ids": group_b},
                        ],
                        "games_per_pair": 1,
                    },
                    # SIM-408: top 2 per group → Final Four (engine treats null from_group as per-pool).
                    "advancement_rules": [
                        {"from_group": None, "qualifier_type": "top_n", "spots": 2, "to_stage": 2},
                    ],
                },
                {
                    "stage_number": 2,
                    "name": "Final Four",
                    "format": "single_elim",
                    "config": {"team_count": 4, "seeded": True, "default_games": 1},
                    "advancement_rules": [],
                },
            ],
            recipes=[
                {
                    "kind": RECIPE_GROUP_WINNERS,
                    "edition": "this",
                    "target_series_key": GAC_SERIES_KEY,
                    "source_stage_number": 1,
                    "spots": 2,
                    "notes": _NOTES[RECIPE_GROUP_WINNERS],
                },
                {
                    "kind": RECIPE_GROUP_NON_WINNERS,
                    "edition": "this",
                    "target_series_key": GAC_SERIES_KEY,
                    "source_stage_number": 1,
                    "spots": 1,
                    "notes": _NOTES[RECIPE_GROUP_NON_WINNERS],
                },
                {
                    "kind": RECIPE_FINISH_BAND,
                    "edition": "this",
                    "target_series_key": GAC_SERIES_KEY,
                    "source_stage_number": 1,
                    "place_from": 3,
                    "place_to": 4,
                    "notes": _NOTES[RECIPE_FINISH_BAND],
                },
                {
                    "kind": RECIPE_TOP_N_STAGE,
                    "edition": "this",
                    "target_series_key": GAC_SERIES_KEY,
                    "source_stage_number": 2,
                    "top_n": 2,
                    "notes": _NOTES[RECIPE_TOP_N_STAGE],
                },
            ],
        ):
            changed = True

    if changed:
        db.flush()
    return changed


def authored_recipe_kinds_toward_gac(db: Session) -> set[str]:
    """Kinds that currently own at least one QualifierSpot aimed at GAC."""
    season_state = db.get(CurrentSeasonState, 1)
    season = int(season_state.season) if season_state is not None else None
    found: set[str] = set()

    # League-table bids (no source tournament / recipe row on a cup).
    table_spots = list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id.is_(None),
                QualifierSpot.qualifier_type.in_(("league_champion", "league_top_n")),
            )
        ).all()
    )
    for spot in table_spots:
        if season is not None and int(spot.target_season) != season:
            continue
        key = (spot.target_series_key or "").strip().lower()
        if key in {GAC_SERIES_KEY, "gac"} or (spot.target_tournament_id and _is_gac_id(db, spot.target_tournament_id)):
            found.add(RECIPE_LEAGUE_TABLE)

    recipes = list(db.scalars(select(BerthRecipe)).all())
    for recipe in recipes:
        if recipe.kind not in RECIPE_KINDS:
            continue
        key = (recipe.target_series_key or "").strip().lower()
        if key in {GAC_SERIES_KEY, "gac"} or key.endswith(":gac"):
            found.add(recipe.kind)
            continue
        # league_playoff recipes may target GAC via expanded spots even when series was rebound.
        spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.recipe_id == recipe.id)).all())
        for spot in spots:
            sk = (spot.target_series_key or "").strip().lower()
            if sk in {GAC_SERIES_KEY, "gac"} or (
                spot.target_tournament_id and _is_gac_id(db, spot.target_tournament_id)
            ):
                found.add(recipe.kind)
                break
    return found


def missing_recipe_kinds_toward_gac(db: Session) -> set[str]:
    """Kinds not yet authored toward GAC."""
    return set(RECIPE_KINDS) - authored_recipe_kinds_toward_gac(db)


def run_forced_backfill_scenario(db: Session) -> dict:
    """Reproducible G-12: same club wins STEC + STLC → Late champion spot ``backfilled``.

    Completes both cups in-memory (entries + champion status), syncs berths, and
    returns fill states for assertions / commissioner checklist.
    """
    season_state = db.get(CurrentSeasonState, 1)
    assert season_state is not None
    season = int(season_state.season)
    apply_super_test_gac_matrix(db)
    db.flush()

    early = _tournament_by_abbr(db, ABBR_EARLY_CUP, season)
    late = _tournament_by_abbr(db, ABBR_LATE_CUP, season)
    if early is None or late is None:
        raise RuntimeError("Forced backfill cups STEC/STLC missing after apply.")

    teams = _club_team_ids(db, limit=4)
    if len(teams) < 2:
        raise RuntimeError("Need at least two club teams for forced backfill.")
    champ_id, runner_id = teams[0], teams[1]
    champ = db.get(Team, champ_id)
    runner = db.get(Team, runner_id)
    assert champ is not None and runner is not None

    _complete_cup_as(db, early, champion=champ, runner_up=runner, field_ids=teams)
    _complete_cup_as(db, late, champion=champ, runner_up=runner, field_ids=teams)

    sync_qualifier_spots_for_source_tournament(db, early.id)
    sync_qualifier_spots_for_source_tournament(db, late.id)
    db.flush()

    early_spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == early.id)).all())
    late_spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == late.id)).all())
    late_by_type = {spot.qualifier_type: spot for spot in late_spots}

    return {
        "season": season,
        "champion_team_id": champ.id,
        "runner_up_team_id": runner.id,
        "early_fill": [(s.qualifier_type, s.fill_state, s.assigned_team_id) for s in early_spots],
        "late_fill": [(s.qualifier_type, s.fill_state, s.assigned_team_id) for s in late_spots],
        "late_winner_backfilled": (late_by_type.get("tournament_winner") is not None)
        and (late_by_type["tournament_winner"].fill_state == "backfilled"),
        "late_winner_team_id": getattr(late_by_type.get("tournament_winner"), "assigned_team_id", None),
    }


def league_gac_kind_present(db: Session, league_id: int) -> bool:
    from backend.berth_recipes import league_table_gac_spots

    return bool(league_table_gac_spots(db, league_id))


# --- internals -----------------------------------------------------------------


def _is_gac_id(db: Session, tournament_id: int) -> bool:
    row = db.get(Tournament, tournament_id)
    return row is not None and (row.type or "").lower() == "gac"


def _expand_gac_field(db: Session, gac: Tournament, *, team_count: int) -> bool:
    """Widen Super Test GAC so recipe overlays can assemble alongside the 16-path baseline."""
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == gac.id, TournamentStage.stage_number > 0)
        .order_by(TournamentStage.stage_number.asc())
    )
    if stage is None:
        return False
    config = dict(stage.config or {})
    current = int(config.get("team_count") or 0)
    if current >= team_count:
        return False
    config["team_count"] = team_count
    stage.config = config
    db.flush()
    return True


def _tournament_by_abbr(db: Session, abbreviation: str, season: int) -> Tournament | None:
    return db.scalar(
        select(Tournament).where(Tournament.abbreviation == abbreviation, Tournament.season == season)
    )


def _league_by_abbr(db: Session, abbreviation: str) -> League | None:
    return db.scalar(select(League).where(League.abbreviation == abbreviation))


def _club_team_ids(db: Session, *, limit: int, league_ids: list[int] | None = None) -> list[int]:
    query = select(Team.id).where(Team.league_id.isnot(None)).order_by(Team.id.asc()).limit(limit)
    if league_ids:
        query = (
            select(Team.id)
            .where(Team.league_id.in_(league_ids))
            .order_by(Team.id.asc())
            .limit(limit)
        )
    return list(db.scalars(query).all())


def _ensure_table_league(db: Session) -> League:
    existing = _league_by_abbr(db, ABBR_TABLE_LEAGUE)
    if existing is not None:
        return existing
    return create_league_from_payload(
        db,
        {
            "name": "Super Test Table League",
            "abbreviation": ABBR_TABLE_LEAGUE,
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 40},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {
                    "name": f"STTL {label}",
                    "nick_name": label,
                    "abbreviation": f"T{label[:1]}{i}",
                    "country": "Germany",
                    "city": "Berlin",
                    "subleague": "Main",
                    "division": "Main",
                }
                for i, label in enumerate(("Alpha", "Bravo", "Charlie", "Delta"), start=1)
            ],
            "playoff": {"enabled": False, "gac_berth": {"enabled": True, "spots": 1}},
        },
    )


def _ensure_lab_league(db: Session, *, name: str, abbreviation: str, divisions: tuple[str, ...]) -> League:
    existing = _league_by_abbr(db, abbreviation)
    if existing is not None:
        return existing
    # Prefix team abbreviations with the league abbr so STTN/STDW never collide.
    prefix = abbreviation[-2:] if len(abbreviation) >= 2 else abbreviation
    if len(divisions) == 1:
        div_name = divisions[0]
        teams = [
            {
                "name": f"{abbreviation} {label}",
                "nick_name": label,
                "abbreviation": f"{prefix}{i}",
                "country": "Japan",
                "city": "Tokyo",
                "subleague": "Main",
                "division": div_name,
            }
            for i, label in enumerate(("One", "Two", "Three", "Four"), start=1)
        ]
        structure = [{"name": "Main", "divisions": [{"name": div_name}]}]
    else:
        teams = []
        for index, div_name in enumerate(divisions):
            for j, label in enumerate(("A", "B"), start=1):
                n = index * 2 + j
                teams.append(
                    {
                        "name": f"{abbreviation} {div_name}{label}",
                        "nick_name": f"{div_name}{label}",
                        "abbreviation": f"{prefix}{n}",
                        "country": "Japan",
                        "city": "Osaka",
                        "subleague": "Main",
                        "division": div_name,
                    }
                )
        structure = [{"name": "Main", "divisions": [{"name": d} for d in divisions]}]
    return create_league_from_payload(
        db,
        {
            "name": name,
            "abbreviation": abbreviation,
            "region": "Eastern Asia",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 40},
            "subleagues": structure,
            "teams": teams,
            "playoff": {"enabled": False},
        },
    )


def _ensure_playoff_with_recipe(
    db: Session,
    *,
    season: int,
    league: League,
    name: str,
    abbreviation: str,
    recipe: dict,
) -> bool:
    existing = _tournament_by_abbr(db, abbreviation, season)
    if existing is not None:
        kinds = {row.kind for row in db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == existing.id))}
        if recipe["kind"] in kinds:
            # Re-sync so target series stays bound to GAC after repairs.
            sync_berth_recipes(db, existing, berth_recipe_payloads(db, existing.id) or [recipe])
            return False
        sync_berth_recipes(db, existing, [recipe])
        return True
    create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": abbreviation,
            "type": "postseason_i",
            "phase": "postseason_i",
            "season": season,
            "team_source": "club",
            "league_id": league.id,
            "is_recurring": True,
            "recurrence_years": 1,
            "entry_config": {
                "rules": [{"scope": "league", "selection": "top_n", "spots": 4, "after": 0}],
                "seeding": {"order": "rule_order", "bracket": "standard"},
            },
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Playoffs",
                    "format": "single_elim",
                    "config": {"team_count": 4, "seeded": True, "default_games": 1},
                }
            ],
            "berth_recipes": [recipe],
        },
    )
    return True


def _reopen_ghost_bracket_destination(db: Session, tournament: Tournament, to_stage: TournamentStage) -> bool:
    """Reopen a SE dest that completed with zero games so Final Four is playable again."""
    if to_stage.format not in {
        "single_elim",
        "double_elim",
        "triple_elim",
        "best_of_series",
    }:
        return False
    game_count = (
        db.scalar(select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == to_stage.id)) or 0
    )
    if game_count > 0 or to_stage.status != "complete":
        return False

    changed = False
    to_stage.status = "pending"
    to_stage.current_bracket_round = None
    changed = True
    if tournament.status == "complete":
        tournament.status = "in_progress"
    for entry in list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == to_stage.id)).all()
    ):
        if entry.status in {"eliminated", "champion"}:
            entry.status = "active"
            changed = True
    return changed


def _ensure_cup_advancement_rules(db: Session, tournament: Tournament, stages: list[dict]) -> bool:
    """Add missing stage→stage advancement rules from the authoring payload.

    Never deletes berth recipes or existing matching rules. When rules are newly
    added onto an already-complete source stage, re-run advancement so an empty
    Final Four (etc.) fills on existing Super Test saves (SIM-408).

    Also reopens ghost-complete destinations (status complete, 0 games) left by a
    calendar step that simmed Final Four before advancement existed, and schedules
    the SE bracket so Home/tournament UI can show games and the calendar can move on.
    """
    stage_rows = list(
        db.scalars(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)).all()
    )
    stage_by_number = {
        int(stage.stage_number): stage for stage in stage_rows if int(stage.stage_number or 0) > 0
    }
    changed = False
    stages_needing_advance: list[TournamentStage] = []
    dests_to_ready: list[TournamentStage] = []

    for stage_payload in stages:
        from_num = int(stage_payload.get("stage_number") or 0)
        from_stage = stage_by_number.get(from_num)
        if from_stage is None:
            continue
        wanted_rules = list(stage_payload.get("advancement_rules") or [])
        if not wanted_rules:
            continue
        existing_rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == from_stage.id
                )
            ).all()
        )
        added_for_stage = False
        for rule_payload in wanted_rules:
            to_num = int(rule_payload["to_stage"])
            to_stage = stage_by_number.get(to_num)
            if to_stage is None:
                continue
            qtype = str(rule_payload["qualifier_type"])
            spots = int(rule_payload["spots"])
            already = any(
                rule.qualifier_type == qtype
                and int(rule.spots) == spots
                and rule.to_stage_id == to_stage.id
                for rule in existing_rules
            )
            if not already:
                db.add(
                    TournamentAdvancementRule(
                        from_stage_id=from_stage.id,
                        to_stage_id=to_stage.id,
                        from_group_id=None,
                        to_group_id=None,
                        qualifier_type=qtype,
                        spots=spots,
                    )
                )
                changed = True
                added_for_stage = True

            game_count = (
                db.scalar(
                    select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == to_stage.id)
                )
                or 0
            )
            entry_count = (
                db.scalar(
                    select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == to_stage.id)
                )
                or 0
            )
            # Source finished but dest empty / ghost-complete / filled-but-unscheduled
            # → re-advance + reopen + schedule (mid-session soft-lock recovery).
            dest_team_count = int((to_stage.config or {}).get("team_count") or 0)
            underfilled = dest_team_count > 0 and entry_count < dest_team_count
            needs_advance = entry_count == 0 or underfilled or added_for_stage
            needs_schedule = entry_count >= 2 or needs_advance
            needs_ready = from_stage.status == "complete" and game_count == 0 and (
                needs_advance or to_stage.status == "complete" or needs_schedule
            )
            if needs_ready:
                if needs_advance and from_stage not in stages_needing_advance:
                    stages_needing_advance.append(from_stage)
                if _reopen_ghost_bracket_destination(db, tournament, to_stage):
                    changed = True
                if needs_schedule and to_stage not in dests_to_ready:
                    dests_to_ready.append(to_stage)

        if added_for_stage and from_stage.status == "complete":
            if from_stage not in stages_needing_advance:
                stages_needing_advance.append(from_stage)

    if stages_needing_advance:
        db.flush()
        for from_stage in stages_needing_advance:
            _advance_stage_entries(db, from_stage)
            changed = True

    if dests_to_ready:
        db.flush()
        for to_stage in dests_to_ready:
            entry_count = (
                db.scalar(
                    select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == to_stage.id)
                )
                or 0
            )
            game_count = (
                db.scalar(
                    select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == to_stage.id)
                )
                or 0
            )
            if entry_count < 2 or game_count > 0:
                continue
            if to_stage.status == "complete":
                to_stage.status = "pending"
                to_stage.current_bracket_round = None
            if tournament.status == "complete":
                tournament.status = "in_progress"
            # Schedule bracket games without auto-simming — user plays Final Four.
            if to_stage.status == "pending":
                initialize_stage(db, to_stage.id)
                changed = True
            elif to_stage.status == "in_progress" and game_count == 0:
                initialize_stage(db, to_stage.id)
                changed = True

    return changed


def _ensure_cup(
    db: Session,
    *,
    season: int,
    name: str,
    abbreviation: str,
    phase: str,
    team_ids: list[int],
    stages: list[dict],
    recipes: list[dict],
) -> bool:
    existing = _tournament_by_abbr(db, abbreviation, season)
    if existing is not None:
        changed = False
        existing_kinds = {
            row.kind
            for row in db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == existing.id))
        }
        wanted = {row["kind"] for row in recipes}
        if not (wanted <= existing_kinds):
            sync_berth_recipes(db, existing, recipes)
            changed = True
        # SIM-408: berth kinds alone must not skip missing Group Stage → Final Four rules.
        if _ensure_cup_advancement_rules(db, existing, stages):
            changed = True
        return changed
    if not team_ids:
        return False
    create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": abbreviation,
            "type": "league_cup",
            "phase": phase,
            "season": season,
            "team_source": "club",
            "is_recurring": True,
            "recurrence_years": 1,
            "entry_config": {"team_ids": team_ids},
            "stages": stages,
            "berth_recipes": recipes,
        },
    )
    return True


def _complete_cup_as(
    db: Session,
    tournament: Tournament,
    *,
    champion: Team,
    runner_up: Team,
    field_ids: list[int],
) -> None:
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id, TournamentStage.stage_number > 0)
        .order_by(TournamentStage.stage_number.asc())
    )
    assert stage is not None
    # Clear prior entries so re-runs stay deterministic.
    for entry in list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    ):
        db.delete(entry)
    db.flush()
    ordered = [champion.id, runner_up.id] + [tid for tid in field_ids if tid not in {champion.id, runner_up.id}]
    for seed, team_id in enumerate(ordered, start=1):
        status = "champion" if team_id == champion.id else "eliminated"
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team_id,
                seed=seed,
                status=status,
            )
        )
    tournament.status = "complete"
    db.flush()
