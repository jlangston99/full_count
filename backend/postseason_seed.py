from __future__ import annotations

"""
FILE GUIDE — postseason and international tournament seeding
============================================================
What this file does:
    Creates and repairs tournament rows: league playoffs, World Cup, WBC, GAC,
    and regional cups. Resolves entry_config (who qualifies) and syncs bracket
    structure with seed_data specs.

Who calls it:
    seed.py at initial seed, repair_database(), and season rollover logic.

Key concepts:
    - entry_config: JSON rules listing nations, divisions, or qualifier sources.
    - GAC: Global Assembly of Champions — end-of-year club championship.
    - Qualifier spots: berths earned in prior tournaments/leagues.
"""

import copy

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.creation import create_tournament_from_payload
from backend.models import (
    League,
    LeagueDivision,
    Nation,
    QualifierSpot,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentStage,
)
from backend.prestige import resolve_tournament_prestige_default
from backend.region_data import NATION_NAME_ALIASES, nation_id_by_name, nation_source_ids_for_league_region
from backend.ballpark_seed_data import apply_tournament_host_config
from backend.seed_data import TOURNAMENT_SPECS
from backend.tournament_recurrence import (
    STAGE_RUNTIME_CONFIG_KEYS,
    resolve_create_recurrence,
    tournament_occurs_in_season,
)

POSTSEASON_START_SEASON = 2000
GAC_TOURNAMENT_NAME = "Global Assembly of Champions"
GAC_TOURNAMENT_ABBR = "GAC"
WBC_TOURNAMENT_NAME = "World Baseball Classic"
WBC_TOURNAMENT_ABBR = "WBC"


def _divisions_for_league(db: Session, league_id: int) -> list[LeagueDivision]:
    return list(
        db.scalars(
            select(LeagueDivision)
            .where(LeagueDivision.league_id == league_id)
            .order_by(LeagueDivision.subleague_id, LeagueDivision.name, LeagueDivision.id)
        ).all()
    )


def resolve_entry_config_division_names(
    db: Session,
    league_id: int,
    entry_config: dict,
) -> dict:
    """Resolve division_name / subleague_name references to scope_id; does not derive entry rules."""
    from backend.models import LeagueSubLeague

    resolved = copy.deepcopy(entry_config)
    divisions = _divisions_for_league(db, league_id)
    divisions_by_name = {division.name: division.id for division in divisions}
    divisions_by_sub_and_name: dict[tuple[str, str], int] = {}
    subleagues = list(
        db.scalars(
            select(LeagueSubLeague)
            .where(LeagueSubLeague.league_id == league_id)
            .order_by(LeagueSubLeague.id.asc())
        ).all()
    )
    subleagues_by_id = {sub.id: sub.name for sub in subleagues}
    subleagues_by_name = {sub.name: sub.id for sub in subleagues}
    for division in divisions:
        sub_name = subleagues_by_id.get(division.subleague_id or -1)
        if sub_name:
            divisions_by_sub_and_name[(sub_name, division.name)] = division.id

    for rule in resolved.get("rules", []):
        scope = rule.get("scope")
        if scope == "division":
            division_name = rule.get("division_name")
            if division_name is None:
                continue
            subleague_name = rule.get("subleague_name")
            division_id = None
            if subleague_name:
                division_id = divisions_by_sub_and_name.get((subleague_name, division_name))
            if division_id is None:
                division_id = divisions_by_name.get(division_name)
            if division_id is None:
                raise ValueError(f"Division {division_name!r} not found for league_id={league_id}")
            rule["scope_id"] = division_id
        elif scope == "subleague":
            subleague_name = rule.get("subleague_name")
            if subleague_name is None:
                continue
            subleague_id = subleagues_by_name.get(subleague_name)
            if subleague_id is None:
                raise ValueError(f"Subleague {subleague_name!r} not found for league_id={league_id}")
            rule["scope_id"] = subleague_id
    return resolved


def _division_ids_for_league_id(db: Session, league_id: int) -> list[int] | None:
    divisions = _divisions_for_league(db, league_id)
    if not divisions:
        return None
    return [division.id for division in divisions]


def resolve_national_entry_config(db: Session, entry_config: dict) -> dict:
    """Resolve nation_names / region / all_nations sources to nation_ids for seeding."""
    resolved = copy.deepcopy(entry_config)
    name_to_id = {nation.name: nation.id for nation in db.scalars(select(Nation)).all()}

    def lookup_nation_id(name: str) -> int | None:
        stripped = name.strip()
        candidates = [stripped, NATION_NAME_ALIASES.get(stripped, stripped)]
        for alias, canonical in NATION_NAME_ALIASES.items():
            if canonical == stripped:
                candidates.append(alias)
        for candidate in candidates:
            nation_id = name_to_id.get(candidate)
            if nation_id is not None:
                return nation_id
        return None

    def names_to_ids(names: list[str]) -> list[int]:
        ids: list[int] = []
        for name in names:
            nation_id = lookup_nation_id(name)
            if nation_id is None:
                raise ValueError(f"Nation {name!r} not found when resolving tournament entry_config")
            ids.append(nation_id)
        return ids

    source = resolved.get("source")
    if source == "qualifiers":
        return {}
    if source == "all_nations":
        nations = list(db.scalars(select(Nation).order_by(Nation.id)).all())
        draw = resolved.get("draw") or "round_robin"
        if draw == "flat":
            return {"nation_ids": [nation.id for nation in nations]}
        group_count = int(resolved.get("group_count", 6))
        group_names = list(resolved.get("group_names") or [])
        if len(group_names) != group_count:
            group_names = [f"Group {chr(ord('A') + index)}" for index in range(group_count)]
        seeding_order = (resolved.get("seeding") or {}).get("order") or "config_order"
        if draw == "pots" and seeding_order == "national_ranking":
            from backend.nation_ratings import rating_lookup

            ratings = rating_lookup(db)

            def nation_sort_key(nation: Nation) -> tuple[float, str]:
                rating = ratings.get(nation.id, {}).get("elo_rating", 0)
                return (-float(rating), nation.name)

            ordered = sorted(nations, key=nation_sort_key)
            groups = [{"name": group_name, "nation_ids": []} for group_name in group_names]
            # Pots of `group_count`: pot 0 = strongest band, dealt one per group.
            for pot_start in range(0, len(ordered), group_count):
                pot = ordered[pot_start : pot_start + group_count]
                for index, nation in enumerate(pot):
                    groups[index % group_count]["nation_ids"].append(nation.id)
            return {"groups": groups, "seeding": resolved.get("seeding") or {"order": seeding_order}}

        groups = [{"name": group_name, "nation_ids": []} for group_name in group_names]
        for index, nation in enumerate(nations):
            groups[index % group_count]["nation_ids"].append(nation.id)
        return {"groups": groups}

    if source == "region":
        region = resolved.get("region")
        if not region:
            raise ValueError("Regional entry_config requires region.")
        csv_ids = nation_source_ids_for_league_region(region)
        id_by_name = nation_id_by_name()
        name_by_csv_id = {csv_id: name for name, csv_id in id_by_name.items()}
        nation_names = [name_by_csv_id[csv_id] for csv_id in csv_ids if csv_id in name_by_csv_id]
        group_count = resolved.get("group_count")
        if group_count is not None:
            group_names = list(resolved.get("group_names") or [])
            if len(group_names) != int(group_count):
                group_names = [f"Group {chr(ord('A') + index)}" for index in range(int(group_count))]
            groups = [{"name": group_name, "nation_names": []} for group_name in group_names]
            for index, nation_name in enumerate(nation_names):
                groups[index % int(group_count)]["nation_names"].append(nation_name)
            for group in groups:
                group["nation_ids"] = names_to_ids(group.pop("nation_names"))
            return {"groups": groups}
        return {"nation_ids": names_to_ids(nation_names)}

    if "groups" in resolved:
        for group in resolved["groups"]:
            if "nation_names" in group:
                group["nation_ids"] = names_to_ids(group.pop("nation_names"))
    if "nation_names" in resolved:
        resolved["nation_ids"] = names_to_ids(resolved.pop("nation_names"))
    return resolved


def _resolve_entry_config(
    db: Session,
    spec: dict,
    *,
    league: League | None,
) -> dict | None:
    entry_config = spec.get("entry_config")
    if entry_config is None:
        return None
    team_source = spec.get("team_source")
    tournament_type = spec.get("type")
    if team_source == "national" or tournament_type == "international":
        return resolve_national_entry_config(db, entry_config)
    if league is not None:
        return resolve_entry_config_division_names(db, league.id, entry_config)
    return copy.deepcopy(entry_config)


def _spec_to_payload(
    spec: dict,
    *,
    league: League | None,
    start_season: int,
    entry_config: dict | None,
) -> dict:
    host_config = apply_tournament_host_config(spec.get("abbreviation"), spec)
    is_recurring, recurrence_years = resolve_create_recurrence(spec, spec.get("type"))
    payload = {
        "name": spec["name"],
        "abbreviation": spec.get("abbreviation"),
        "type": spec["type"],
        "team_source": spec.get("team_source", "club"),
        "season": start_season,
        "phase": spec["phase"],
        "entry_config": entry_config,
        "logo_path": spec.get("logo_path"),
        "status": spec.get("status", "upcoming"),
        "is_recurring": is_recurring,
        "recurrence_years": recurrence_years,
        "stages": spec.get("stages", []),
        "qualifier_spots": spec.get("qualifier_spots") or [],
        "host_cities": host_config.get("host_cities"),
        "host_city_rotation": host_config.get("host_city_rotation"),
        "prestige": spec.get(
            "prestige",
            resolve_tournament_prestige_default(spec.get("name"), spec.get("abbreviation")),
        ),
    }
    # SIM-392: youth U18/U21 specs carry age_band into create_tournament_from_payload.
    if spec.get("age_band"):
        payload["age_band"] = spec["age_band"]
    if league is not None:
        payload["league_id"] = league.id
    return payload


def _create_tournament_from_spec(
    db: Session,
    spec: dict,
    *,
    league: League | None,
    start_season: int,
) -> Tournament:
    entry_config = _resolve_entry_config(db, spec, league=league)
    tournament_type = spec.get("type")
    team_source = spec.get("team_source")
    if tournament_type == "international" or team_source == "national":
        payload = _spec_to_payload(
            spec,
            league=league,
            start_season=start_season,
            entry_config=entry_config,
        )
        return create_tournament_from_payload(db, payload)

    host_config = apply_tournament_host_config(spec.get("abbreviation"), spec)
    is_recurring, recurrence_years = resolve_create_recurrence(spec, tournament_type)
    tournament = Tournament(
        name=spec["name"],
        abbreviation=spec.get("abbreviation"),
        type=spec["type"],
        team_source=spec.get("team_source", "club"),
        season=start_season,
        phase=spec["phase"],
        league_id=league.id if league is not None else None,
        entry_config=entry_config,
        logo_path=spec.get("logo_path"),
        status=spec.get("status", "upcoming"),
        stage_count=len(spec.get("stages", [])),
        is_recurring=is_recurring,
        recurrence_years=recurrence_years if is_recurring else None,
        host_cities=host_config.get("host_cities"),
        host_city_rotation=host_config.get("host_city_rotation"),
        prestige=spec.get(
            "prestige",
            resolve_tournament_prestige_default(spec.get("name"), spec.get("abbreviation")),
        ),
        legacy_awarded=False,
    )
    db.add(tournament)
    db.flush()

    stage_lookup: dict[int, TournamentStage] = {}
    for index, stage_spec in enumerate(spec.get("stages", []), start=1):
        stage_number = int(stage_spec.get("stage_number", index))
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=stage_number,
            name=stage_spec["name"],
            format=stage_spec["format"],
            config=dict(stage_spec.get("config") or {}),
            status=stage_spec.get("status", "pending"),
            current_bracket_round=stage_spec.get("current_bracket_round"),
        )
        db.add(stage)
        db.flush()
        stage_lookup[stage_number] = stage

    # Multi-stage league playoffs (e.g. Super Test NABL pods → Final) need advancement rows.
    for stage_spec in spec.get("stages", []) or []:
        from_number = int(stage_spec.get("stage_number") or 0)
        from_stage = stage_lookup.get(from_number)
        if from_stage is None:
            continue
        for advancement in stage_spec.get("advancement_rules") or []:
            to_number = int(advancement.get("to_stage") or 0)
            to_stage = stage_lookup.get(to_number)
            if to_stage is None:
                continue
            db.add(
                TournamentAdvancementRule(
                    from_stage_id=from_stage.id,
                    to_stage_id=to_stage.id,
                    from_group_id=None,
                    to_group_id=None,
                    qualifier_type=str(advancement.get("qualifier_type") or "winner"),
                    spots=int(advancement.get("spots") or 1),
                )
            )
    db.flush()
    return tournament


def _playoff_spec_for_league(league: League) -> dict | None:
    return next(
        (item for item in TOURNAMENT_SPECS if item.get("league_abbreviation") == league.abbreviation),
        None,
    )


def _expected_playoff_configs(db: Session, league: League, spec: dict) -> tuple[dict, dict]:
    entry_config = spec.get("entry_config")
    if entry_config is None:
        raise ValueError(f"Playoff spec for {league.abbreviation} missing entry_config.")
    resolved_entry = resolve_entry_config_division_names(db, league.id, entry_config)
    stages = spec.get("stages") or []
    bracket_config = stages[0].get("config") or {} if stages else {}
    return resolved_entry, bracket_config


# Runtime sim state preserved when merging seed bracket defaults onto live stages.
# Blueprint identity keys (me_team_count / me_format / …): without these,
# ensure_multi_elim_config rebuilds an empty me_state and wipes in-progress results.
_BRACKET_RUNTIME_CONFIG_KEYS = tuple(STAGE_RUNTIME_CONFIG_KEYS)

_LEGACY_PLAY_IN_BRACKET_KEYS = (
    "play_in_byes",
    "winners_seeds",
    "entry_by_finish",
    "entry_pool_ranks",
)


def _merge_bracket_config(existing: dict | None, expected: dict) -> dict:
    """Apply seed bracket defaults without wiping in-progress series state."""
    merged = dict(expected)
    if existing:
        for key in _BRACKET_RUNTIME_CONFIG_KEYS:
            if key in existing:
                merged[key] = existing[key]
    return merged


def _strip_legacy_play_in_bracket_keys(config: dict, *, expected: dict | None = None) -> dict:
    """Remove obsolete play-in keys that are not part of the expected bracket config.

    Split-entry keys (winners_seeds / entry_by_finish) are kept when the expected
    Euro stage 3 config includes them.
    """
    cleaned = dict(config)
    expected = expected or {}
    for key in _LEGACY_PLAY_IN_BRACKET_KEYS:
        if key in expected:
            continue
        cleaned.pop(key, None)
    seeding = dict(cleaned.get("seeding") or {})
    expected_seeding = expected.get("seeding") or {}
    expected_initial = expected_seeding.get("initial", "last_round")
    if seeding.get("initial") == "split_bracket" and expected_initial != "split_bracket":
        seeding["initial"] = expected_initial
        cleaned["seeding"] = seeding
    elif expected_seeding:
        seeding.setdefault("initial", expected_initial)
        if "reseed_each_round" in expected_seeding:
            seeding["reseed_each_round"] = expected_seeding["reseed_each_round"]
        cleaned["seeding"] = seeding
    return cleaned


def _euro_stage3_needs_structural_reset(current: dict | None, expected: dict) -> bool:
    """True when Euro stage 3 is not the expected 16-team split-entry bracket."""
    from backend.sim.multi_elim_bracket import blueprint_for_format

    current = current or {}
    expected_team_count = int(expected["team_count"])
    if int(current.get("team_count") or 0) != expected_team_count:
        return True
    if int(current.get("winners_seeds") or 0) != int(expected.get("winners_seeds") or 0):
        return True
    if not current.get("entry_by_finish") and expected.get("entry_by_finish"):
        return True
    if (current.get("seeding") or {}).get("initial") != (expected.get("seeding") or {}).get("initial"):
        return True
    # Legacy 24-team embedded play-in (team_count already checked) still had play_in_byes
    # with a larger winners_seeds band than the modern 8+8 split.
    if int(current.get("play_in_byes") or 0) and int(current.get("winners_seeds") or 0) > int(
        expected.get("winners_seeds") or 0
    ):
        return True
    me_state = current.get("me_state") or {}
    if me_state.get("play_in_reseed_applied") and not me_state.get("split_entry_losers_seeded"):
        return True
    if current.get("me_slots"):
        stored_me_team_count = int(current.get("me_team_count") or 0)
        expected_me_team_count = blueprint_for_format("double_elim", expected_team_count).team_count
        if stored_me_team_count != expected_me_team_count:
            return True
    return False


def _stage_has_bracket_runtime(db: Session, stage: TournamentStage) -> bool:
    """True when a bracket stage has games or persisted multi-elim runtime state."""
    from sqlalchemy import func

    from backend.models import TournamentGame

    config = stage.config or {}
    if config.get("me_state") or config.get("me_slots"):
        return True
    game_count = db.scalar(
        select(func.count()).select_from(TournamentGame).where(TournamentGame.stage_id == stage.id)
    )
    return bool(game_count)


def _repair_playoff_tournament_config(
    db: Session,
    tournament: Tournament,
    spec: dict,
    *,
    league: League,
) -> bool:
    expected_entry, expected_bracket = _expected_playoff_configs(db, league, spec)
    changed = False
    if tournament.entry_config != expected_entry:
        tournament.entry_config = expected_entry
        changed = True

    # Plain: Postseason I should stay yearly unless a custom cadence was set.
    is_recurring, recurrence_years = resolve_create_recurrence(spec, spec.get("type"))
    if not tournament.is_recurring and is_recurring:
        tournament.is_recurring = True
        tournament.recurrence_years = recurrence_years or 1
        changed = True
    elif tournament.is_recurring and (tournament.recurrence_years is None or int(tournament.recurrence_years or 0) < 1):
        tournament.recurrence_years = recurrence_years or 1
        changed = True

    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    if stage is not None and stage.format == "single_elim":
        merged_config = _merge_bracket_config(stage.config, expected_bracket)
        if stage.config != merged_config:
            stage.config = merged_config
            changed = True
    return changed


def repair_league_playoff_tournaments(
    db: Session,
    *,
    start_season: int = POSTSEASON_START_SEASON,
) -> bool:
    """Refresh playoff entry/bracket configs when specs change (all seasons)."""
    del start_season  # legacy kw; repair every edition so mid-save specs stay current
    changed = False
    for spec in TOURNAMENT_SPECS:
        if spec.get("type") != "postseason_i":
            continue
        league = db.scalar(
            select(League).where(League.abbreviation == spec.get("league_abbreviation"))
        )
        if league is None:
            continue
        tournaments = db.scalars(
            select(Tournament).where(Tournament.abbreviation == spec.get("abbreviation"))
        ).all()
        for tournament in tournaments:
            if _repair_playoff_tournament_config(db, tournament, spec, league=league):
                changed = True
    return changed


def repair_world_cup_bracket_config(db: Session) -> bool:
    """Fix World Cup bracket stage configs when seed specs change.

    Repairs both Stage 3 (independent 6×4 playoff brackets) and Stage 5
    (64-team final bracket). Preserves in-progress me_state / series results.
    """
    from backend.seed_data import world_cup_spec
    from backend.sim.multi_elim_sim import ensure_multi_elim_config, refresh_reseed_slot_teams
    from sqlalchemy.orm.attributes import flag_modified

    stages = world_cup_spec()["stages"]
    bracket_specs = [
        stage
        for stage in stages
        if stage.get("format") == "double_elim"
        and stage.get("name") in {"Playoff Brackets", "Final Bracket"}
    ]
    changed = False
    for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "WC")).all():
        for stage_spec in bracket_specs:
            expected_config = stage_spec["config"]
            stage_number = int(stage_spec["stage_number"])
            stage = db.scalar(
                select(TournamentStage)
                .where(
                    and_(
                        TournamentStage.tournament_id == tournament.id,
                        TournamentStage.stage_number == stage_number,
                    )
                )
            )
            if stage is None or stage.format != "double_elim" or stage.status == "complete":
                continue
            merged = _merge_bracket_config(stage.config, expected_config)
            # Keep seeding.reseed_each_round aligned with the authored spec even
            # when other seeding keys already exist on the live stage.
            expected_seeding = expected_config.get("seeding") or {}
            if expected_seeding:
                seeding = dict(merged.get("seeding") or {})
                for key in (
                    "initial",
                    "reseed_each_round",
                    "reseed_metric",
                    "shuffle_within_band",
                    "order_band_by_stage_record",
                ):
                    if key in expected_seeding and seeding.get(key) != expected_seeding[key]:
                        seeding[key] = expected_seeding[key]
                merged["seeding"] = seeding
            # Independent mini-brackets never cross-reseed (fixed tree per bracket).
            if int(merged.get("independent_bracket_count") or 0) > 1:
                seeding = dict(merged.get("seeding") or {})
                if seeding.get("reseed_each_round") is not False:
                    seeding["reseed_each_round"] = False
                    merged["seeding"] = seeding
            if stage.config != merged:
                stage.config = merged
                flag_modified(stage, "config")
                changed = True
                db.flush()

            blueprint = ensure_multi_elim_config(db, stage)
            config = stage.config or {}
            refresh_reseed_slot_teams(db, stage, blueprint, config)
            config = stage.config or {}
            # Re-assert after ensure/refresh — nested JSON can lag without flush.
            if int(config.get("independent_bracket_count") or 0) > 1:
                seeding = dict(config.get("seeding") or {})
                if seeding.get("reseed_each_round") is not False:
                    seeding["reseed_each_round"] = False
                    config["seeding"] = seeding
                    stage.config = config
                    flag_modified(stage, "config")
                    changed = True
                    db.flush()
            before = list((config.get("me_state") or {}).get("winners_reseeded_rounds") or [])
            after = list(((stage.config or {}).get("me_state") or {}).get("winners_reseeded_rounds") or [])
            if after != before:
                changed = True
            losers_before = list((config.get("me_state") or {}).get("losers_reseeded_rounds") or [])
            losers_after = list(((stage.config or {}).get("me_state") or {}).get("losers_reseeded_rounds") or [])
            if losers_after != losers_before:
                changed = True
    # nationalstart-style 16×8 Bracket Qualifiers (no GF, WB+LB advance).
    if repair_world_cup_stage2_bracket_qualifiers(db):
        changed = True
    return changed


_WORLD_CUP_STAGE2_NO_GF_NAMES = frozenset({"Bracket Qualifiers"})
_WORLD_CUP_TOURNAMENT_NAMES = frozenset({"World Cup", "World National Cup"})
_WORLD_CUP_STAGE2_EXPECTED = {
    "team_count": 128,
    "seeded": True,
    "default_games": 1,
    "independent_bracket_count": 16,
    "teams_per_bracket": 8,
    "no_grand_finals": True,
    "advance_wb_and_lb": True,
    "opening_seed_allocation": "contiguous",
    "seeding": {
        "initial": "by_source_group",
        "reseed_each_round": False,
    },
}
_WORLD_CUP_STAGE2_ADVANCE_SPOTS = 32


def _world_cup_stage2_needs_no_gf_repair(stage: TournamentStage) -> bool:
    """True when Bracket Qualifiers is not yet 16×8 no-GF independent DE."""
    if stage.format != "double_elim" or stage.name not in _WORLD_CUP_STAGE2_NO_GF_NAMES:
        return False
    config = stage.config or {}
    if int(config.get("independent_bracket_count") or 0) != 16:
        return True
    if int(config.get("teams_per_bracket") or 0) != 8:
        return True
    if not (config.get("no_grand_finals") or config.get("advance_wb_and_lb")):
        return True
    if (config.get("opening_seed_allocation") or "").strip().lower() != "contiguous":
        return True
    if any("GF-" in key for key in (config.get("me_slots") or {})):
        return True
    if list(config.get("me_grand_final_slots") or []):
        return True
    return False


def _remap_bracket_qualifier_seeds_from_groups(
    db: Session,
    *,
    group_stage: TournamentStage,
    bracket_stage: TournamentStage,
) -> bool:
    """Rewrite Stage 2 seeds so each Stage 1 group fills one contiguous mini-bracket."""
    from backend.sim.bracket_seeding import _by_source_group_seed_map
    from backend.sim.tournament_engine import _ordered_group_entries, _pool_stage_wins

    stage1_entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == group_stage.id)).all()
    )
    stage2_entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == bracket_stage.id)).all()
    )
    if not stage2_entries:
        return False
    stage2_by_team = {entry.team_id: entry for entry in stage2_entries}
    pool_wins = _pool_stage_wins(db, group_stage.id)
    spots = max(1, int((bracket_stage.config or {}).get("teams_per_bracket") or 8))
    selected_with_rank: list[tuple[TournamentEntry, int]] = []
    group_ids = sorted({entry.group_id for entry in stage1_entries if entry.group_id is not None})
    for group_id in group_ids:
        ordered = _ordered_group_entries(db, group_stage, stage1_entries, pool_wins, group_id)
        for pool_rank, entry in enumerate(ordered[:spots], start=1):
            if entry.team_id in stage2_by_team:
                selected_with_rank.append((entry, pool_rank))
    if not selected_with_rank:
        return False
    seed_map = _by_source_group_seed_map(selected_with_rank, start_seed=1)
    changed = False
    for entry in stage2_entries:
        new_seed = seed_map.get(entry.team_id)
        if new_seed is None or entry.seed == new_seed:
            continue
        entry.seed = new_seed
        changed = True
    return changed


def repair_world_cup_stage2_bracket_qualifiers(db: Session) -> bool:
    """Repair nationalstart-style World Cup Stage 2 to 16×8 no-GF dual-advance DE.

    Resets an already-complete single 128-team tree, rebuilds independent
    blueprints, remaps seeds by Stage 1 group, fixes the Stage 2→3 winner rule
    to 32 berths, and rewinds Stage 3 so it can receive the new field.
    """
    from backend.sim.multi_elim_sim import ensure_multi_elim_config
    from backend.sim.tournament_engine import _reset_multi_elim_stage
    from sqlalchemy.orm.attributes import flag_modified

    changed = False
    tournaments = db.scalars(
        select(Tournament).where(Tournament.name.in_(tuple(_WORLD_CUP_TOURNAMENT_NAMES)))
    ).all()
    for tournament in tournaments:
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        stage_by_number = {stage.stage_number: stage for stage in stages}
        group_stage = stage_by_number.get(1)
        bracket_stage = stage_by_number.get(2)
        pool_stage = stage_by_number.get(3)
        if group_stage is None or bracket_stage is None:
            continue
        if not _world_cup_stage2_needs_no_gf_repair(bracket_stage):
            # Still ensure advancement spots when config already looks correct.
            rule = db.scalar(
                select(TournamentAdvancementRule).where(
                    and_(
                        TournamentAdvancementRule.from_stage_id == bracket_stage.id,
                        TournamentAdvancementRule.to_stage_id == (pool_stage.id if pool_stage else -1),
                    )
                )
            )
            if (
                rule is not None
                and pool_stage is not None
                and (
                    rule.qualifier_type != "winner"
                    or int(rule.spots or 0) != _WORLD_CUP_STAGE2_ADVANCE_SPOTS
                )
            ):
                rule.qualifier_type = "winner"
                rule.spots = _WORLD_CUP_STAGE2_ADVANCE_SPOTS
                changed = True
            continue

        # Structural rebuild: wipe prior 128-team GF tree and runtime results.
        _reset_multi_elim_stage(db, bracket_stage)
        config = dict(bracket_stage.config or {})
        for key in (
            "me_slots",
            "me_waves",
            "me_grand_final_slots",
            "me_team_count",
            "me_format",
            "me_state",
            "series_wins",
            "slot_meta",
            "loss_counts",
        ):
            config.pop(key, None)
        config.update(_WORLD_CUP_STAGE2_EXPECTED)
        bracket_stage.config = config
        flag_modified(bracket_stage, "config")
        bracket_stage.status = "pending"
        bracket_stage.current_bracket_round = None
        changed = True
        db.flush()

        if _remap_bracket_qualifier_seeds_from_groups(
            db, group_stage=group_stage, bracket_stage=bracket_stage
        ):
            changed = True

        ensure_multi_elim_config(db, bracket_stage)
        config = bracket_stage.config or {}
        if any("GF-" in key for key in (config.get("me_slots") or {})):
            raise RuntimeError("SIM-207 repair left grand-final slots on Bracket Qualifiers")
        if int(config.get("independent_bracket_count") or 0) != 16:
            raise RuntimeError("SIM-207 repair failed to set independent_bracket_count=16")

        if pool_stage is not None:
            rule = db.scalar(
                select(TournamentAdvancementRule).where(
                    and_(
                        TournamentAdvancementRule.from_stage_id == bracket_stage.id,
                        TournamentAdvancementRule.to_stage_id == pool_stage.id,
                    )
                )
            )
            if rule is None:
                db.add(
                    TournamentAdvancementRule(
                        from_stage_id=bracket_stage.id,
                        to_stage_id=pool_stage.id,
                        from_group_id=None,
                        to_group_id=None,
                        qualifier_type="winner",
                        spots=_WORLD_CUP_STAGE2_ADVANCE_SPOTS,
                    )
                )
                changed = True
            elif rule.qualifier_type != "winner" or int(rule.spots or 0) != _WORLD_CUP_STAGE2_ADVANCE_SPOTS:
                rule.qualifier_type = "winner"
                rule.spots = _WORLD_CUP_STAGE2_ADVANCE_SPOTS
                changed = True

            # Stage 3 was ghost-started with zero entries under the old format.
            if pool_stage.status != "pending" and (
                db.scalar(
                    select(func.count()).select_from(TournamentEntry).where(
                        TournamentEntry.stage_id == pool_stage.id
                    )
                )
                or 0
            ) == 0:
                pool_stage.status = "pending"
                pool_stage.current_bracket_round = None
                changed = True

        db.flush()
    return changed


def repair_regional_cup_bracket_configs(db: Session) -> bool:
    """Apply AFRC/WAC bracket series defaults without wiping bracket results.

    Africa Cup also migrates to Euro-style dual-pool reverse pairings
    (cross_group_play_in + pool_rank seeds). Unstarted brackets with entries
    are re-seeded from the completed group stage so labels become 1a/8b.
    """
    from backend.seed_data import AFRC_ADVANCE_PER_GROUP, afrc_spec, wac_spec
    from backend.sim.bracket_seeding import assign_bracket_seeds_from_advances
    from backend.sim.group_tiebreakers import resolve_group_standings
    from sqlalchemy.orm.attributes import flag_modified

    expected_by_abbr = {
        "AFRC": afrc_spec()["stages"][1]["config"],
        "WAC": wac_spec()["stages"][1]["config"],
    }
    changed = False
    for abbreviation, expected_config in expected_by_abbr.items():
        for tournament in db.scalars(
            select(Tournament).where(Tournament.abbreviation == abbreviation)
        ).all():
            stage = db.scalar(
                select(TournamentStage).where(
                    and_(
                        TournamentStage.tournament_id == tournament.id,
                        TournamentStage.stage_number == 2,
                    )
                )
            )
            if stage is None or stage.format != "single_elim" or stage.status == "complete":
                continue
            merged = _merge_bracket_config(stage.config, expected_config)
            if stage.config != merged:
                stage.config = merged
                flag_modified(stage, "config")
                changed = True

            if abbreviation != "AFRC" or _stage_has_bracket_runtime(db, stage):
                continue

            # Unstarted AFRC: rebuild pool-rank seeds + group letters from stage 1.
            group_stage = db.scalar(
                select(TournamentStage).where(
                    and_(
                        TournamentStage.tournament_id == tournament.id,
                        TournamentStage.stage_number == 1,
                    )
                )
            )
            if group_stage is None or group_stage.status != "complete":
                continue
            bracket_entries = list(
                db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
            )
            if not bracket_entries:
                continue
            group_entries = list(
                db.scalars(
                    select(TournamentEntry).where(TournamentEntry.stage_id == group_stage.id)
                ).all()
            )
            selected_with_rank: list[tuple[TournamentEntry, int]] = []
            group_ids = sorted({entry.group_id for entry in group_entries if entry.group_id is not None})
            for group_id in group_ids:
                ordered = resolve_group_standings(db, group_stage, group_entries, group_id=group_id)
                for pool_rank, entry in enumerate(ordered[:AFRC_ADVANCE_PER_GROUP], start=1):
                    if any(row.team_id == entry.team_id for row in bracket_entries):
                        selected_with_rank.append((entry, pool_rank))
            if len(selected_with_rank) != len(bracket_entries):
                continue

            config = dict(stage.config or {})
            seed_map = assign_bracket_seeds_from_advances(
                db,
                from_stage=group_stage,
                to_stage=stage,
                selected_with_rank=selected_with_rank,
                config=config,
            )
            entries_changed = False
            for entry in bracket_entries:
                new_seed = seed_map.get(entry.team_id)
                if new_seed is not None and entry.seed != new_seed:
                    entry.seed = new_seed
                    entries_changed = True
            if stage.config != config:
                stage.config = config
                flag_modified(stage, "config")
                changed = True
            if entries_changed:
                changed = True
    return changed


def repair_middle_america_cup_bracket_config(db: Session) -> bool:
    """Ensure MAC championship bracket seats all eight teams on the winners side.

    Older editions used split_bracket + entry_by_finish so pool runners-up opened
    already in the losers bracket. Incomplete stages are upgraded to last_round
    seeding with no losers-side entry band.
    """
    from backend.seed_data import middle_america_cup_spec
    from sqlalchemy.orm.attributes import flag_modified

    expected_config = middle_america_cup_spec()["stages"][2]["config"]
    changed = False
    for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "MAC")).all():
        stage = db.scalar(
            select(TournamentStage).where(
                and_(
                    TournamentStage.tournament_id == tournament.id,
                    TournamentStage.stage_number == 3,
                )
            )
        )
        if stage is None or stage.format != "double_elim" or stage.status == "complete":
            continue
        # Don't rewrite a live bracket mid-series — only stages that haven't started.
        if _stage_has_bracket_runtime(db, stage):
            current = stage.config or {}
            if current.get("entry_by_finish") or current.get("winners_seeds"):
                # Still strip split-entry keys so future reseeds don't reintroduce losers entry,
                # but keep runtime slot/series state.
                merged = _strip_legacy_play_in_bracket_keys(
                    _merge_bracket_config(current, expected_config),
                    expected=expected_config,
                )
                if stage.config != merged:
                    stage.config = merged
                    flag_modified(stage, "config")
                    changed = True
            continue
        merged = _strip_legacy_play_in_bracket_keys(
            _merge_bracket_config(stage.config, expected_config),
            expected=expected_config,
        )
        if stage.config != merged:
            stage.config = merged
            flag_modified(stage, "config")
            changed = True
    return changed


def repair_big_ten_final_config(db: Session) -> bool:
    """Upgrade Big Ten finals to BO7 with the higher seed starting up 1-0."""
    from backend.seed_data import big_ten_spec
    from backend.sim.tournament_engine import _series_wins_from_games
    from sqlalchemy.orm.attributes import flag_modified

    expected_config = big_ten_spec()["stages"][1]["config"]
    handicap = int(expected_config.get("higher_seed_series_handicap") or 0)
    changed = False
    for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "BT")).all():
        stage = db.scalar(
            select(TournamentStage).where(
                and_(
                    TournamentStage.tournament_id == tournament.id,
                    TournamentStage.stage_number == 2,
                )
            )
        )
        if stage is None or stage.format != "single_elim" or stage.status == "complete":
            continue
        merged = _merge_bracket_config(stage.config, expected_config)
        # Credit the head start to unfinished series that predate the handicap:
        # the higher seed's stored total should be real game wins + handicap.
        series_wins = {slot: dict(wins) for slot, wins in (merged.get("series_wins") or {}).items()}
        slot_meta = merged.get("slot_meta") or {}
        for slot, wins in series_wins.items():
            higher_id = (slot_meta.get(slot) or {}).get("higher_seed_id")
            if higher_id is None:
                continue
            real_wins = _series_wins_from_games(db, stage.id, slot)
            target = real_wins.get(str(higher_id), 0) + handicap
            if wins.get(str(higher_id), 0) < target:
                wins[str(higher_id)] = target
        if series_wins:
            merged["series_wins"] = series_wins
        if stage.config != merged:
            stage.config = merged
            flag_modified(stage, "config")
            changed = True
    return changed


def repair_pil_wildcard_structure(db: Session) -> bool:
    """Migrate PIL saves to groups → wildcard round robin → 16-team BO7 bracket.

    Legacy PIL ran two stages (groups, 15-team bracket). The new format sends the
    five 4th-place teams to a wildcard round robin whose winner takes the 16th
    bracket seed. Completed tournaments/brackets are left untouched; a bracket
    that already started is reset because its field grows from 15 to 16 teams.

    Pool-finish group labels are preserved on the bracket; the serializer uses
    the recorded finish rather than the unique bracket seed for those labels.
    """
    from backend.models import TournamentAdvancementRule
    from backend.seed_data import PIL_WILDCARD_ADVANCE, PIL_WILDCARD_RANK, pacific_international_league_spec
    from backend.sim.tournament_engine import _advance_stage_entries, _reset_multi_elim_stage
    from sqlalchemy.orm.attributes import flag_modified

    spec = pacific_international_league_spec()
    expected_wildcard = spec["stages"][1]
    expected_bracket_config = spec["stages"][2]["config"]
    changed = False
    for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "PIL")).all():
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        stage_by_number = {stage.stage_number: stage for stage in stages}
        group_stage = stage_by_number.get(1)
        stage_two = stage_by_number.get(2)
        if group_stage is None or stage_two is None:
            continue

        if stage_two.format == "round_robin":
            # Already migrated — keep the bracket's series defaults fresh.
            bracket_stage = stage_by_number.get(3)
            if (
                bracket_stage is not None
                and bracket_stage.format == "single_elim"
                and bracket_stage.status != "complete"
            ):
                merged = _merge_bracket_config(bracket_stage.config, expected_bracket_config)
                if bracket_stage.config != merged:
                    bracket_stage.config = merged
                    flag_modified(bracket_stage, "config")
                    changed = True
            continue

        # Legacy layout: stage 2 is the 15-team bracket.
        if stage_two.format != "single_elim" or stage_two.status == "complete":
            continue

        bracket_stage = stage_two
        if _stage_has_bracket_runtime(db, bracket_stage) or bracket_stage.status != "pending":
            _reset_multi_elim_stage(db, bracket_stage)
        bracket_stage.stage_number = 3
        bracket_stage.config = dict(expected_bracket_config)
        flag_modified(bracket_stage, "config")
        db.flush()

        wildcard_stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=2,
            name=expected_wildcard["name"],
            format=expected_wildcard["format"],
            config=dict(expected_wildcard["config"]),
            status="pending",
        )
        db.add(wildcard_stage)
        db.flush()

        # Stage 1's top-3 rule already points at the bracket row; add the
        # wildcard rank rule and the wildcard-winner rule.
        db.add(
            TournamentAdvancementRule(
                from_stage_id=group_stage.id,
                to_stage_id=wildcard_stage.id,
                from_group_id=None,
                to_group_id=None,
                qualifier_type="rank_n",
                spots=PIL_WILDCARD_RANK,
            )
        )
        db.add(
            TournamentAdvancementRule(
                from_stage_id=wildcard_stage.id,
                to_stage_id=bracket_stage.id,
                from_group_id=None,
                to_group_id=None,
                qualifier_type="top_n",
                spots=PIL_WILDCARD_ADVANCE,
            )
        )
        tournament.stage_count = 3
        db.flush()

        if group_stage.status == "complete":
            # Re-run advancement so the 4th-place teams populate the wildcard
            # group; teams already entered in the bracket are left untouched.
            _advance_stage_entries(db, group_stage)
        changed = True

    if changed:
        db.flush()
    return changed


def repair_euro_bracket_config(db: Session) -> bool:
    """Migrate Euro saves to the 3-stage groups → play-in → bracket format."""
    from backend.seed_data import the_euro_spec
    from backend.sim.multi_elim_sim import ensure_multi_elim_config, refresh_reseed_slot_teams
    from backend.sim.tournament_engine import _reset_multi_elim_stage
    from sqlalchemy.orm.attributes import flag_modified

    expected_spec = the_euro_spec()
    expected_play_in_config = expected_spec["stages"][1]["config"]
    expected_bracket_config = expected_spec["stages"][2]["config"]
    changed = False
    for tournament in db.scalars(select(Tournament).where(Tournament.abbreviation == "EURO")).all():
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        stage_by_number = {stage.stage_number: stage for stage in stages}

        play_in_stage = stage_by_number.get(2)
        if (
            play_in_stage is not None
            and play_in_stage.format == "single_elim"
            and play_in_stage.status != "complete"
        ):
            merged_play_in = dict(expected_play_in_config)
            if play_in_stage.config != merged_play_in:
                play_in_stage.config = merged_play_in
                flag_modified(play_in_stage, "config")
                changed = True

        bracket_stage = stage_by_number.get(3)
        if bracket_stage is None:
            legacy_bracket = stage_by_number.get(2)
            if legacy_bracket is not None and legacy_bracket.format == "double_elim":
                bracket_stage = legacy_bracket
            else:
                continue

        if bracket_stage.format != "double_elim" or bracket_stage.status == "complete":
            continue

        current = bracket_stage.config or {}
        if _euro_stage3_needs_structural_reset(current, expected_bracket_config):
            if bracket_stage.status != "complete" and _stage_has_bracket_runtime(db, bracket_stage):
                changed = _reset_multi_elim_stage(db, bracket_stage) or changed
            bracket_stage.config = dict(expected_bracket_config)
            flag_modified(bracket_stage, "config")
            changed = True
            if bracket_stage.status != "complete":
                ensure_multi_elim_config(db, bracket_stage)
            continue

        merged = _strip_legacy_play_in_bracket_keys(
            _merge_bracket_config(bracket_stage.config, expected_bracket_config),
            expected=expected_bracket_config,
        )
        if bracket_stage.config != merged:
            bracket_stage.config = merged
            flag_modified(bracket_stage, "config")
            changed = True

        blueprint = ensure_multi_elim_config(db, bracket_stage)
        config = bracket_stage.config or {}
        me_before = dict(config.get("me_state") or {})
        refresh_reseed_slot_teams(db, bracket_stage, blueprint, config)
        me_after = dict((bracket_stage.config or {}).get("me_state") or {})
        if me_after != me_before:
            changed = True
    return changed


def repair_multi_elim_reseed_config(db: Session) -> bool:
    """Backfill missing reseed_each_round on in-progress multi-elim brackets.

    Only fills the key when it is absent — never overwrites an authored False.
    Independent mini-brackets stay fixed-tree (forced False). When the flag is
    off, refresh rebuilds fixed-tree pairings for unplayed rounds; when on,
    refresh re-applies 1vN reseeds.
    """
    from backend.sim.multi_elim_sim import ensure_multi_elim_config, refresh_reseed_slot_teams
    from sqlalchemy.orm.attributes import flag_modified

    changed = False
    for stage in db.scalars(
        select(TournamentStage).where(
            TournamentStage.format.in_(["double_elim", "triple_elim"]),
            TournamentStage.status != "complete",
        )
    ).all():
        config = dict(stage.config or {})
        seeding = dict(config.get("seeding") or {})
        independent = int(config.get("independent_bracket_count") or 0) > 1
        if independent:
            # Independent pots never cross-reseed; keep / force fixed-tree flag.
            if seeding.get("reseed_each_round") is not False:
                seeding["reseed_each_round"] = False
                config["seeding"] = seeding
                stage.config = config
                flag_modified(stage, "config")
                changed = True
        elif "reseed_each_round" not in seeding:
            seeding["reseed_each_round"] = True
            config["seeding"] = seeding
            stage.config = config
            flag_modified(stage, "config")
            changed = True

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        me_before = dict(config.get("me_state") or {})
        refresh_reseed_slot_teams(db, stage, blueprint, config)
        me_after = dict((stage.config or {}).get("me_state") or {})
        if me_after != me_before:
            changed = True
    return changed


def repair_missing_group_tiebreaker_games(db: Session) -> bool:
    """Create missing tiebreaker games for pool stages that need them."""
    """Backfill tiebreaker games for completed pool stages that resolved ties without simulating them."""
    from sqlalchemy import func

    from backend.models import Game, TournamentEntry, TournamentGame, TournamentGroup
    from backend.sim.group_tiebreakers import resolve_group_standings

    changed = False
    for stage in db.scalars(
        select(TournamentStage).where(
            TournamentStage.format.in_(["pool_play", "round_robin"]),
            TournamentStage.status == "complete",
        )
    ).all():
        stage_entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
        for group in groups:
            tb_count = db.scalar(
                select(func.count(TournamentGame.id))
                .join(Game, Game.id == TournamentGame.game_id)
                .where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id == group.id,
                    Game.game_type == "tiebreaker",
                )
            ) or 0
            if tb_count > 0:
                continue
            if len([entry for entry in stage_entries if entry.group_id == group.id]) < 2:
                continue
            resolve_group_standings(db, stage, stage_entries, group_id=group.id, allow_simulation=True)
            new_count = db.scalar(
                select(func.count(TournamentGame.id))
                .join(Game, Game.id == TournamentGame.game_id)
                .where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id == group.id,
                    Game.game_type == "tiebreaker",
                )
            ) or 0
            if new_count > tb_count:
                changed = True
    return changed


def repair_test_tournament_artifacts(db: Session) -> bool:
    """Remove tournaments left behind when tests or debug runs hit the dev database."""
    from backend.creation import delete_tournament
    from backend.test_artifacts import is_test_tournament

    changed = False
    for tournament in db.scalars(select(Tournament)).all():
        if is_test_tournament(tournament):
            delete_tournament(db, tournament.id)
            changed = True
    return changed


def _gac_for_season(db: Session, season: int) -> Tournament | None:
    """Latest GAC edition for a season (type or abbreviation)."""
    return db.scalar(
        select(Tournament)
        .where(
            and_(
                Tournament.season == season,
                or_(Tournament.type == "gac", Tournament.abbreviation == GAC_TOURNAMENT_ABBR),
            )
        )
        .order_by(Tournament.id.desc())
    )


def _is_gac_tournament(tournament: Tournament | None) -> bool:
    if tournament is None:
        return False
    return tournament.type == "gac" or (tournament.abbreviation or "").upper() == GAC_TOURNAMENT_ABBR


def _default_gac_berth_notes(playoff: Tournament, qualifier_type: str) -> str:
    if qualifier_type == "tournament_winner":
        return f"{playoff.name} champion earns a GAC berth."
    if qualifier_type == "league_at_large":
        abbr = playoff.league.abbreviation if playoff.league else "league"
        return (
            f"League table champion from {abbr} earns a GAC berth "
            f"(best record in the full league, not one division); "
            f"if the playoff champion is also the league table champion, "
            f"the league table runner-up qualifies."
        )
    return f"{playoff.name} earns a GAC berth."


def _existing_gac_berth_rows(
    db: Session,
    *,
    gac: Tournament,
    playoff: Tournament,
    qualifier_type: str,
) -> list[QualifierSpot]:
    """Rows that already represent this playoff→GAC logical berth (including unbound clones)."""
    rows = list(
        db.scalars(
            select(QualifierSpot).where(
                and_(
                    QualifierSpot.source_tournament_id == playoff.id,
                    QualifierSpot.qualifier_type == qualifier_type,
                )
            )
        ).all()
    )
    matched: list[QualifierSpot] = []
    for spot in rows:
        if int(spot.target_season) != int(gac.season):
            continue
        if spot.target_tournament_id == gac.id:
            matched.append(spot)
            continue
        if spot.target_tournament_id is None:
            matched.append(spot)
            continue
        target = db.get(Tournament, spot.target_tournament_id)
        if _is_gac_tournament(target) and int(getattr(target, "season", gac.season)) == int(gac.season):
            matched.append(spot)
    return matched


def _ensure_gac_qualifier_spots(
    db: Session,
    gac: Tournament,
    playoff: Tournament,
    qualifiers: list[dict],
    *,
    start_season: int,
) -> bool:
    created = False
    for qualifier in qualifiers:
        qualifier_type = qualifier["qualifier_type"]
        notes = qualifier.get("notes") or _default_gac_berth_notes(playoff, qualifier_type)
        existing_rows = _existing_gac_berth_rows(
            db, gac=gac, playoff=playoff, qualifier_type=qualifier_type
        )
        if existing_rows:
            for spot in existing_rows:
                if spot.target_tournament_id != gac.id:
                    spot.target_tournament_id = gac.id
                    created = True
                if spot.target_season != start_season:
                    spot.target_season = start_season
                    created = True
                if not getattr(spot, "target_series_key", None):
                    spot.target_series_key = "abbr:gac"
                    created = True
                if spot.source_league_id is None and playoff.league_id is not None:
                    spot.source_league_id = playoff.league_id
                    created = True
                if not spot.notes:
                    spot.notes = notes
                    created = True
            continue
        db.add(
            QualifierSpot(
                target_season=start_season,
                target_tournament_id=gac.id,
                target_series_key="abbr:gac",
                source_tournament_id=playoff.id,
                source_league_id=playoff.league_id,
                qualifier_type=qualifier_type,
                spots=int(qualifier.get("spots", 1)),
                notes=notes,
                status="pending",
            )
        )
        created = True
    return created


def _qualifier_spot_keep_score(spot: QualifierSpot) -> tuple[int, int, int, int]:
    """Prefer assigned/confirmed/targeted rows; lowest id wins ties."""
    return (
        1 if spot.assigned_team_id is not None else 0,
        1 if spot.status == "confirmed" else 0,
        1 if spot.target_tournament_id is not None else 0,
        -int(spot.id or 0),
    )


def repair_duplicate_qualifier_spots(db: Session) -> bool:
    """Collapse duplicate GAC berth rows (clone + ensure, cross-season targeting).

    One authored berth (spots=1) should be one QualifierSpot. Recurrence used to
    clone unbound copies while GAC ensure inserted a second targeted row.
    """
    spots = list(db.scalars(select(QualifierSpot)).all())
    if not spots:
        return False
    tournament_ids = {
        value
        for spot in spots
        for value in (spot.source_tournament_id, spot.target_tournament_id)
        if value is not None
    }
    tournaments = {
        tournament.id: tournament
        for tournament in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()
    } if tournament_ids else {}

    changed = False
    for spot in spots:
        source = tournaments.get(spot.source_tournament_id) if spot.source_tournament_id else None
        target = tournaments.get(spot.target_tournament_id) if spot.target_tournament_id else None
        if source is None:
            continue
        this_edition = int(spot.target_season) == int(source.season)
        if (
            this_edition
            and target is not None
            and _is_gac_tournament(target)
            and source.season != target.season
        ):
            season_gac = _gac_for_season(db, source.season)
            if season_gac is not None and season_gac.id != target.id:
                spot.target_tournament_id = season_gac.id
                spot.target_season = source.season
                tournaments[season_gac.id] = season_gac
                changed = True
        elif this_edition and target is None and source.type in {"postseason_i", "postseason"}:
            season_gac = _gac_for_season(db, source.season)
            if season_gac is not None:
                spot.target_tournament_id = season_gac.id
                spot.target_season = source.season
                if spot.source_league_id is None:
                    spot.source_league_id = source.league_id
                tournaments[season_gac.id] = season_gac
                changed = True

    if changed:
        db.flush()
        spots = list(db.scalars(select(QualifierSpot)).all())
        tournaments = {
            tournament.id: tournament
            for tournament in db.scalars(
                select(Tournament).where(
                    Tournament.id.in_(
                        {
                            value
                            for spot in spots
                            for value in (spot.source_tournament_id, spot.target_tournament_id)
                            if value is not None
                        }
                    )
                )
            ).all()
        }

    from backend.qualifier_targets import canonical_berth_group_key

    groups: dict[tuple, list[QualifierSpot]] = {}
    for spot in spots:
        key = canonical_berth_group_key(spot, tournaments=tournaments)
        groups.setdefault(key, []).append(spot)

    for group in groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=_qualifier_spot_keep_score, reverse=True)
        keeper = ordered[0]
        for extra in ordered[1:]:
            if extra.assigned_team_id and extra.assigned_team_id != keeper.assigned_team_id:
                continue
            db.delete(extra)
            changed = True

    if changed:
        db.flush()
    return changed


def _cleanup_orphan_tournament_stages(db: Session) -> bool:
    tournament_ids = set(db.scalars(select(Tournament.id)).all())
    removed = False
    for stage in db.scalars(select(TournamentStage)).all():
        if stage.tournament_id not in tournament_ids:
            db.delete(stage)
            removed = True
    return removed


def _find_league(db: Session, lookup: dict[str, dict], abbreviation: str | None) -> League | None:
    if not abbreviation:
        return None
    entry = lookup.get(abbreviation)
    if entry is None:
        return db.scalar(select(League).where(League.abbreviation == abbreviation))
    return entry["league"]


def _ensure_wbc_qualifier_spots(
    db: Session,
    wbc: Tournament,
    source: Tournament,
    qualifiers: list[dict],
    *,
    start_season: int,
) -> bool:
    created = False
    for qualifier in qualifiers:
        qualifier_type = qualifier["qualifier_type"]
        notes = qualifier.get("notes") or f"{source.name} champion earns a World Baseball Classic berth."
        existing = db.scalar(
            select(QualifierSpot).where(
                and_(
                    QualifierSpot.target_tournament_id == wbc.id,
                    QualifierSpot.source_tournament_id == source.id,
                    QualifierSpot.qualifier_type == qualifier_type,
                )
            )
        )
        if existing is not None:
            continue
        db.add(
            QualifierSpot(
                target_season=start_season,
                target_tournament_id=wbc.id,
                source_tournament_id=source.id,
                source_league_id=None,
                qualifier_type=qualifier_type,
                spots=int(qualifier.get("spots", 1)),
                notes=notes,
                status="pending",
            )
        )
        created = True
    return created


def _ensure_wbc_defending_champion_spot(
    db: Session,
    wbc: Tournament,
    *,
    start_season: int,
) -> bool:
    existing = db.scalar(
        select(QualifierSpot).where(
            and_(
                QualifierSpot.target_tournament_id == wbc.id,
                QualifierSpot.qualifier_type == "defending_champion",
            )
        )
    )
    if existing is not None:
        return False
    db.add(
        QualifierSpot(
            target_season=start_season,
            target_tournament_id=wbc.id,
            source_tournament_id=None,
            source_league_id=None,
            qualifier_type="defending_champion",
            spots=1,
            notes=(
                "Defending World Baseball Classic champion; "
                "first tournament uses World Cup runner-up when no prior WBC exists."
            ),
            status="pending",
        )
    )
    return True


def _find_prior_tournament_edition(
    db: Session,
    *,
    name: str,
    abbreviation: str | None,
    before_season: int,
) -> Tournament | None:
    """Latest prior-season edition of a tournament series (by abbr, else name)."""
    if abbreviation:
        prior = db.scalar(
            select(Tournament)
            .where(
                and_(
                    Tournament.abbreviation == abbreviation,
                    Tournament.season < before_season,
                )
            )
            .order_by(Tournament.season.desc(), Tournament.id.desc())
        )
        if prior is not None:
            return prior
    return db.scalar(
        select(Tournament)
        .where(and_(Tournament.name == name, Tournament.season < before_season))
        .order_by(Tournament.season.desc(), Tournament.id.desc())
    )


def _series_anchor_season(
    db: Session,
    *,
    name: str,
    abbreviation: str | None,
    fallback: int,
) -> int:
    """Earliest season on record for this series, else ``fallback``."""
    if abbreviation:
        earliest = db.scalar(
            select(Tournament.season)
            .where(Tournament.abbreviation == abbreviation)
            .order_by(Tournament.season.asc(), Tournament.id.asc())
        )
        if earliest is not None:
            return int(earliest)
    earliest = db.scalar(
        select(Tournament.season).where(Tournament.name == name).order_by(Tournament.season.asc(), Tournament.id.asc())
    )
    return int(earliest) if earliest is not None else fallback


def _effective_cadence_for_spec(
    db: Session,
    spec: dict,
    *,
    start_season: int,
) -> tuple[bool, int | None, int]:
    """
    Resolve is_recurring, recurrence_years, and anchor for a seed spec.

    Prefers the latest prior DB edition so UI cadence edits apply on rollover;
    falls back to the static seed spec and POSTSEASON_START_SEASON.
    """
    prior = _find_prior_tournament_edition(
        db,
        name=spec["name"],
        abbreviation=spec.get("abbreviation"),
        before_season=start_season,
    )
    if prior is not None:
        anchor = _series_anchor_season(
            db,
            name=prior.name,
            abbreviation=prior.abbreviation,
            fallback=prior.season,
        )
        return bool(prior.is_recurring), prior.recurrence_years, anchor
    is_recurring, recurrence_years = resolve_create_recurrence(spec, spec.get("type"))
    return is_recurring, recurrence_years, POSTSEASON_START_SEASON


def create_tournaments_from_specs(
    db: Session,
    lookup: dict[str, dict],
    *,
    start_season: int = POSTSEASON_START_SEASON,
) -> dict[str, Tournament]:
    """Create tournaments from TOURNAMENT_SPECS for a season, respecting cadence."""
    created: dict[str, Tournament] = {}
    gac: Tournament | None = None
    wbc: Tournament | None = None
    playoffs: list[Tournament] = []

    for spec in TOURNAMENT_SPECS:
        abbr = spec.get("abbreviation")
        is_recurring, recurrence_years, anchor_season = _effective_cadence_for_spec(
            db, spec, start_season=start_season
        )
        # Plain: Skip off-years (e.g. World Cup cadence 2 → no edition in odd years).
        if not tournament_occurs_in_season(
            start_season,
            is_recurring=is_recurring,
            recurrence_years=recurrence_years,
            anchor_season=anchor_season,
        ):
            continue

        existing = None
        if abbr:
            existing = db.scalar(
                select(Tournament).where(
                    and_(Tournament.season == start_season, Tournament.abbreviation == abbr)
                )
            )
        if existing is None:
            existing = db.scalar(
                select(Tournament).where(
                    and_(Tournament.season == start_season, Tournament.name == spec["name"])
                )
            )
        if existing is not None:
            # Plain: Keep stored cadence in sync with the effective series settings.
            existing.is_recurring = is_recurring
            existing.recurrence_years = recurrence_years if is_recurring else None
            if spec.get("type") == "gac":
                gac = existing
            elif spec.get("abbreviation") == WBC_TOURNAMENT_ABBR:
                wbc = existing
            elif spec.get("type") == "postseason_i":
                playoffs.append(existing)
            if abbr:
                created[abbr] = existing
            continue

        league = _find_league(db, lookup, spec.get("league_abbreviation"))
        tournament = _create_tournament_from_spec(db, spec, league=league, start_season=start_season)
        # Plain: Persist UI-edited cadence onto the new edition (seed spec may be stale).
        tournament.is_recurring = is_recurring
        tournament.recurrence_years = recurrence_years if is_recurring else None
        if abbr:
            created[abbr] = tournament
        if spec.get("type") == "gac":
            gac = tournament
        elif abbr == WBC_TOURNAMENT_ABBR:
            wbc = tournament
        elif spec.get("type") == "postseason_i":
            playoffs.append(tournament)

    if gac is not None:
        for spec in TOURNAMENT_SPECS:
            if spec.get("type") != "postseason_i":
                continue
            playoff = created.get(spec["abbreviation"])
            if playoff is None:
                continue
            _ensure_gac_qualifier_spots(
                db,
                gac,
                playoff,
                spec.get("gac_qualifiers") or [],
                start_season=start_season,
            )
        # SIM-390 P-06: league specs may declare table GAC berths without a playoff tournament.
        from backend.berth_recipes import (
            apply_league_gac_table_berth,
            sync_league_table_gac_berths_onto_gac,
        )

        for row in lookup.values():
            berth = (row.get("spec") or {}).get("gac_table_berth")
            if not berth:
                continue
            league = row.get("league")
            if league is None:
                continue
            apply_league_gac_table_berth(db, league, berth)
        sync_league_table_gac_berths_onto_gac(db, gac)
        repair_duplicate_qualifier_spots(db)

    if wbc is not None:
        _ensure_wbc_defending_champion_spot(db, wbc, start_season=start_season)
        for spec in TOURNAMENT_SPECS:
            wbc_qualifiers = spec.get("wbc_qualifiers") or []
            if not wbc_qualifiers:
                continue
            source = created.get(spec.get("abbreviation"))
            if source is None:
                continue
            _ensure_wbc_qualifier_spots(
                db,
                wbc,
                source,
                wbc_qualifiers,
                start_season=start_season,
            )

    return created


def ensure_gac_tournament(db: Session, *, start_season: int = POSTSEASON_START_SEASON) -> bool:
    """Create GAC tournament and qualifier spots if missing; return True if changed."""
    """Backfill GAC and league playoffs on worlds seeded before full tournament support."""
    changed = _cleanup_orphan_tournament_stages(db)
    lookup_rows = db.scalars(select(League)).all()
    lookup = {league.abbreviation: {"league": league} for league in lookup_rows}
    before = {
        row.abbreviation
        for row in db.scalars(
            select(Tournament).where(Tournament.season == start_season)
        ).all()
        if row.abbreviation
    }
    create_tournaments_from_specs(db, lookup, start_season=start_season)
    from backend.tournament_recurrence import ensure_history_recurring_editions, tournament_identity_key

    skip_identities = {tournament_identity_key(spec) for spec in TOURNAMENT_SPECS}
    history_created = ensure_history_recurring_editions(
        db, start_season, skip_identities=skip_identities
    )
    if history_created:
        changed = True
    if repair_league_playoff_tournaments(db, start_season=start_season):
        changed = True
    if repair_duplicate_qualifier_spots(db):
        changed = True
    after = {
        row.abbreviation
        for row in db.scalars(
            select(Tournament).where(Tournament.season == start_season)
        ).all()
        if row.abbreviation
    }
    return changed or before != after


def create_gac_tournament(db: Session, *, start_season: int = POSTSEASON_START_SEASON) -> Tournament:
    """Create the Global Assembly of Champions tournament row."""
    existing = db.scalar(
        select(Tournament).where(
            and_(Tournament.season == start_season, Tournament.abbreviation == GAC_TOURNAMENT_ABBR)
        )
    )
    if existing is not None:
        return existing
    lookup_rows = db.scalars(select(League)).all()
    lookup = {league.abbreviation: {"league": league} for league in lookup_rows}
    created = create_tournaments_from_specs(db, lookup, start_season=start_season)
    return created[GAC_TOURNAMENT_ABBR]


# Backward-compatible helpers used in tests.
def _create_playoff_tournament(
    db: Session,
    league: League,
    division_ids: list[int],
    *,
    start_season: int,
) -> Tournament:
    del division_ids
    spec = _playoff_spec_for_league(league)
    if spec is None:
        raise ValueError(f"No playoff spec found for league {league.abbreviation}.")
    existing = db.scalar(
        select(Tournament).where(
            and_(Tournament.season == start_season, Tournament.abbreviation == spec["abbreviation"])
        )
    )
    if existing is not None:
        return existing
    return _create_tournament_from_spec(db, spec, league=league, start_season=start_season)
