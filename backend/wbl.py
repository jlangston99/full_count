"""
FILE GUIDE â€” World Baseball League ladder (SIM-306)
====================================================
What this file does:
    Creates and repairs the 13 Big XII Tables events (family key ``wbl``).
    The ladder stays off until the world flag ``wbl_enabled`` is on (SIM-318).
    Saves that already have a ladder are grandfathered on. Year 1 snapshots one
    Elo cut when the ladder is created. Empty rungs filled after that take only
    nations not already placed. Later years take finish bands only. Conference
    XIII redraws four random groups every year. No GAC berth is authored.

Who calls it:
    seed repair and prepare_new_season, only when the flag is on. World rules
    turns the flag on and calls ``ensure_wbl_ladder`` for the next eligible
    season. The family hub API reads ``family_hub_payload``.
"""

from __future__ import annotations

import copy
import random

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.logo_utils import resolve_logo_path, resolve_logo_variants
from backend.models import (
    Ballpark,
    BerthRecipe,
    CurrentSeasonState,
    Game,
    Nation,
    QualifierSpot,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
    WorldMeta,
)

FAMILY_KEY = "wbl"
# Public URL/API slug. Storage and tournament.family_key stay ``wbl``.
FAMILY_PATH_KEY = "bigxii"
FAMILY_KEY_ALIASES = frozenset({FAMILY_KEY, FAMILY_PATH_KEY})
FAMILY_NAME = "Big XII Tables"
# One mark on disk: Big_XII_Tables_BXII_â€¦. Tier names add a roman token
# (I, II, â€¦ XIII). Only "XII" is already inside "Big XII", so a name match
# used to attach this file to Conference XII and leave the other twelve blank.
FAMILY_LOGO_NAME = "Big XII Tables"
FAMILY_LOGO_ABBR = "BXII"
TIER_COUNT = 13
CONFERENCE_SIZE = 12
BOTTOM_FIELD = 112
GROUP_COUNT = 4
GROUP_SIZE = 28

_ROMAN = (
    "I",
    "II",
    "III",
    "IV",
    "V",
    "VI",
    "VII",
    "VIII",
    "IX",
    "X",
    "XI",
    "XII",
    "XIII",
)

WBL_TIEBREAKERS = ["h2h", "mini_table", "run_diff", "seed"]

WBL_RULE_PACK = {
    "uses_dh": True,
    "extra_inning_ghost_runner": True,
    "ghost_runner_from_inning": 10,
    "ghost_steps": [
        {"from_inning": 10, "bases": [1]},
        {"from_inning": 11, "bases": [1, 2]},
        {"from_inning": 12, "bases": [1, 2, 3]},
    ],
    "mercy_rule_enabled": True,
    "mercy_steps": [
        {"after_inning": 3, "run_diff": 30},
        {"after_inning": 4, "run_diff": 25},
        {"after_inning": 5, "run_diff": 20},
        {"after_inning": 6, "run_diff": 15},
        {"after_inning": 7, "run_diff": 10},
        {"after_inning": 8, "run_diff": 8},
    ],
    "tie_after_inning": 12,
    "tied_game_result": "tie",
}


def conference_name(tier: int) -> str:
    """Display name for one rung. Tier 13 is the 112-nation event."""
    return f"{FAMILY_NAME} {_ROMAN[tier - 1]}"


def conference_roman(tier: int) -> str:
    """Roman numeral for one rung (I … XIII)."""
    return _ROMAN[int(tier) - 1]


def conference_short_name(tier: int) -> str:
    """Human table label without the family prefix (e.g. Tables VII)."""
    return f"Tables {conference_roman(tier)}"


def rewrite_legacy_brand_text(text: str | None) -> str | None:
    """SIM-526: map leftover Conference chrome onto Tables branding."""
    if text is None:
        return None
    raw = str(text)
    if "Conference" not in raw and "conference" not in raw:
        return raw
    out = raw.replace("Big XII Conference", FAMILY_NAME)
    if out == "Conference Table":
        return "Table"
    if out == "Conference":
        return "Table"
    # Hub / rules copy that still said "conference" after FAMILY_NAME renamed.
    out = out.replace("12-team conference", "12-team table")
    out = out.replace("Per conference", "Per table")
    out = out.replace("per conference", "per table")
    out = out.replace("each conference", "each table")
    out = out.replace("Every conference", "Every table")
    out = out.replace("every conference", "every table")
    out = out.replace("this conference", "this table")
    out = out.replace("a conference", "a table")
    out = out.replace("conferences", "tables")
    out = out.replace("conference", "table")
    return out


def tournament_display_name(tournament: Tournament) -> str:
    """User-facing ladder event name; never leave Big XII Conference in the UI."""
    if uses_family_logo(tournament):
        tier = int(getattr(tournament, "family_tier", None) or 0)
        if 1 <= tier <= TIER_COUNT:
            return conference_name(tier)
        branded = rewrite_legacy_brand_text(tournament.name)
        return branded or FAMILY_NAME
    return tournament.name or ""


def stage_display_name(stage_name: str | None, *, wbl: bool = False) -> str | None:
    """Stage chrome for Big XII: Conference Table → Table."""
    if not wbl:
        return stage_name
    return rewrite_legacy_brand_text(stage_name)


def group_display_name(group_name: str | None, *, wbl: bool = False) -> str | None:
    """Group chrome for Big XII: Conference → Table."""
    if not wbl:
        return group_name
    return rewrite_legacy_brand_text(group_name)


def conference_abbreviation(tier: int) -> str:
    """Stable series abbreviation. Identity key is ``abbr:`` plus this, lowercased."""
    return f"XII-{_ROMAN[tier - 1]}"


def legacy_conference_abbreviation(tier: int) -> str:
    """Pre-SIM-350 abbreviation (WBL-I … WBL-XIII)."""
    return f"WBL-{_ROMAN[tier - 1]}"


def series_key_for_tier(tier: int) -> str:
    return f"abbr:{conference_abbreviation(tier).lower()}"


def _rewrite_wbl_series_key(key: str | None) -> str | None:
    """Map ``abbr:wbl-{roman}`` → ``abbr:xii-{roman}``. Leave other keys alone."""
    if not key:
        return key
    text = str(key).strip()
    lower = text.lower()
    prefix = "abbr:wbl-"
    if not lower.startswith(prefix):
        return key
    roman = lower[len(prefix) :]
    if roman.upper() not in _ROMAN:
        return key
    return f"abbr:xii-{roman}"


def repair_wbl_abbreviations_to_xii(db: Session) -> bool:
    """SIM-350: rename stored WBL-* conference abbrs and series keys to XII-*."""
    changed = False
    legacy_to_new = {
        legacy_conference_abbreviation(tier): conference_abbreviation(tier)
        for tier in range(1, TIER_COUNT + 1)
    }
    for tournament in db.scalars(select(Tournament)).all():
        abbr = (tournament.abbreviation or "").strip()
        if abbr in legacy_to_new:
            tournament.abbreviation = legacy_to_new[abbr]
            changed = True
            continue
        if tournament.family_key != FAMILY_KEY:
            continue
        tier = int(tournament.family_tier or 0)
        if not (1 <= tier <= TIER_COUNT):
            continue
        wanted = conference_abbreviation(tier)
        if abbr == wanted:
            continue
        # Standard ladder editions only — leave probe abbrs like WBL-KEEP alone.
        if abbr == legacy_conference_abbreviation(tier) or not abbr:
            tournament.abbreviation = wanted
            changed = True

    for spot in db.scalars(select(QualifierSpot).where(QualifierSpot.target_series_key.isnot(None))).all():
        rewritten = _rewrite_wbl_series_key(spot.target_series_key)
        if rewritten != spot.target_series_key:
            spot.target_series_key = rewritten
            changed = True
    for recipe in db.scalars(select(BerthRecipe).where(BerthRecipe.target_series_key.isnot(None))).all():
        rewritten = _rewrite_wbl_series_key(recipe.target_series_key)
        if rewritten != recipe.target_series_key:
            recipe.target_series_key = rewritten
            changed = True
    return changed


def uses_family_logo(tournament: Tournament) -> bool:
    """True when the event should wear the shared Big XII mark, not a tier file."""
    return getattr(tournament, "family_key", None) == FAMILY_KEY or getattr(tournament, "type", None) == "wbl"


def family_logo_fields() -> dict:
    """Shared Big XII Tables mark for hub root and calendar family rows."""
    variants = resolve_logo_variants("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR)
    path, primary, secondary = resolve_logo_path("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR)
    return {
        "logo_path": variants.get("main") or path,
        "logo_paths": variants,
        "logo_missing": not variants,
        "color_primary": primary,
        "color_secondary": secondary,
    }


def event_logo_fields(tournament: Tournament) -> dict:
    """Logo payload for one ladder event. Falls back to the family mark."""
    name = tournament.name
    abbreviation = tournament.abbreviation
    variants = resolve_logo_variants("tournaments", name, abbreviation)
    if not variants and uses_family_logo(tournament):
        name = FAMILY_LOGO_NAME
        abbreviation = FAMILY_LOGO_ABBR
        variants = resolve_logo_variants("tournaments", name, abbreviation)
    path, primary, secondary = resolve_logo_path("tournaments", name, abbreviation)
    return {
        "logo_path": variants.get("main") or path,
        "logo_paths": variants,
        "logo_missing": not variants,
        "color_primary": primary,
        "color_secondary": secondary,
    }


def configured_nation_ids(tournament: Tournament) -> list[int]:
    """Nation ids authored on the event, group order then flat list. No duplicates."""
    config = tournament.entry_config or {}
    ordered: list[int] = []
    seen: set[int] = set()
    grouped = config.get("groups") or []
    sources = []
    if grouped:
        for group in grouped:
            sources.extend(group.get("nation_ids") or [])
    else:
        sources.extend(config.get("nation_ids") or [])
    for raw in sources:
        nation_id = int(raw)
        if nation_id in seen:
            continue
        seen.add(nation_id)
        ordered.append(nation_id)
    return ordered


def nation_mark_payloads(db: Session, nation_ids: list[int]) -> list[dict]:
    """Nation rows with the same logo fields national events already use."""
    if not nation_ids:
        return []
    nations = {
        nation.id: nation
        for nation in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    }
    names = [nation.name for nation in nations.values()]
    teams = (
        list(db.scalars(select(Team).where(Team.league_id.is_(None), Team.name.in_(names))).all())
        if names
        else []
    )
    team_by_name: dict[str, Team] = {}
    for team in teams:
        current = team_by_name.get(team.name)
        if current is None or (team.country == team.name and current.country != current.name):
            team_by_name[team.name] = team
    rows: list[dict] = []
    for nation_id in nation_ids:
        nation = nations.get(nation_id)
        if nation is None:
            continue
        team = team_by_name.get(nation.name)
        logo_abbr = (team.abbreviation if team is not None else None) or nation.abbreviation
        variants = resolve_logo_variants("nations", nation.name, logo_abbr)
        rows.append(
            {
                "id": team.id if team is not None else None,
                "nation_id": nation.id,
                "team_id": team.id if team is not None else None,
                "name": nation.name,
                "nick_name": team.nick_name if team is not None else "",
                "abbreviation": logo_abbr,
                "display_name": nation.name,
                "is_national": True,
                "logo_path": variants.get("main"),
                "logo_paths": variants,
                "logo_missing": not variants,
                "color_primary": team.color_primary if team is not None else None,
                "color_secondary": team.color_secondary if team is not None else None,
            }
        )
    return rows


def partition_ranked_ids(ranked_ids: list[int]) -> dict[int, list[int]]:
    """Ranks 1â€“12 â†’ I, 13â€“24 â†’ II, â€¦ 133â€“144 â†’ XII, the rest â†’ XIII.

    ``ranked_ids`` is best-first. Every id appears once.
    """
    slices: dict[int, list[int]] = {}
    for tier in range(1, 13):
        start = (tier - 1) * CONFERENCE_SIZE
        slices[tier] = list(ranked_ids[start : start + CONFERENCE_SIZE])
    slices[13] = list(ranked_ids[CONFERENCE_SIZE * 12 :])
    return slices


def wbl_backfill_season(db: Session) -> int:
    """This season while the year is still in the offseason, otherwise next season."""
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return 1
    from backend.sim.season_schedule import wbl_joins_this_season

    if wbl_joins_this_season(db, state):
        return int(state.season)
    return int(state.season) + 1


def _ranked_nation_ids(db: Session) -> list[int]:
    from backend.nation_ratings import ensure_all_nation_ratings, rating_lookup

    ensure_all_nation_ratings(db)
    lookup = rating_lookup(db)
    nations = list(db.scalars(select(Nation).order_by(Nation.id)).all())

    def sort_key(nation: Nation) -> tuple:
        info = lookup.get(nation.id) or {}
        rank = info.get("elo_rank")
        if rank is None:
            return (10**9, nation.id)
        return (int(rank), nation.id)

    return [nation.id for nation in sorted(nations, key=sort_key)]


def _elo_entry_config(tier: int, nation_ids: list[int]) -> dict:
    if tier >= 13:
        # Flat list. Groups are drawn at random when the stage opens â€” not pots.
        return {"nation_ids": list(nation_ids), "seeding": {"order": "config_order"}}
    return {
        "groups": [{"name": "Table", "nation_ids": list(nation_ids)}],
        "seeding": {"order": "national_ranking"},
    }


def _stage_payload(tier: int) -> dict:
    if tier >= 13:
        groups = [{"name": f"Group {chr(ord('A') + index)}"} for index in range(GROUP_COUNT)]
        config = {
            "groups": groups,
            "games_per_pair": 1,
            "team_count": BOTTOM_FIELD,
            "group_draw": "random",
            "keep_groups": False,
            "tiebreakers": list(WBL_TIEBREAKERS),
        }
        return {
            "stage_number": 1,
            "name": "Group Stage",
            "format": "round_robin",
            "config": config,
            "status": "pending",
            "groups": groups,
        }
    config = {
        "groups": [{"name": "Table"}],
        "group_name": "Table",
        "games_per_pair": 2,
        "team_count": CONFERENCE_SIZE,
        "tiebreakers": list(WBL_TIEBREAKERS),
    }
    return {
        "stage_number": 1,
        "name": "Table",
        "format": "round_robin",
        "config": config,
        "status": "pending",
        "groups": [{"name": "Table"}],
    }


def _movement_recipes(tier: int) -> list[dict]:
    """Next-edition bands. Tables I's top four stay; nothing sits above it."""
    if tier >= 13:
        return [
            {
                "kind": "group_winners",
                "edition": "next",
                "target_series_key": series_key_for_tier(12),
                "source_stage_number": 1,
                "spots": GROUP_COUNT,
                "notes": "Group winners promote to Big XII Tables XII",
            },
            {
                "kind": "group_non_winners",
                "edition": "next",
                "target_series_key": series_key_for_tier(13),
                "source_stage_number": 1,
                "spots": BOTTOM_FIELD - GROUP_COUNT,
                "notes": "Everyone else stays in Big XII Tables XIII",
            },
        ]
    promote_tier = 1 if tier == 1 else tier - 1
    relegate_tier = tier + 1
    promote_note = (
        "Places 1â€“4 stay in Big XII Tables I"
        if tier == 1
        else f"Places 1â€“4 promote to {conference_name(promote_tier)}"
    )
    return [
        {
            "kind": "finish_band",
            "edition": "next",
            "target_series_key": series_key_for_tier(promote_tier),
            "source_stage_number": 1,
            "place_from": 1,
            "place_to": 4,
            "notes": promote_note,
        },
        {
            "kind": "finish_band",
            "edition": "next",
            "target_series_key": series_key_for_tier(tier),
            "source_stage_number": 1,
            "place_from": 5,
            "place_to": 8,
            "notes": f"Places 5â€“8 stay in {conference_name(tier)}",
        },
        {
            "kind": "finish_band",
            "edition": "next",
            "target_series_key": series_key_for_tier(relegate_tier),
            "source_stage_number": 1,
            "place_from": 9,
            "place_to": 12,
            "notes": f"Places 9â€“12 relegate to {conference_name(relegate_tier)}",
        },
    ]


def _usa_nation_id(db: Session) -> int | None:
    nation = db.scalar(select(Nation).where(Nation.name == "USA"))
    if nation is None:
        nation = db.scalar(select(Nation).where(Nation.abbreviation == "USA"))
    return nation.id if nation is not None else None


def _host_fields(db: Session) -> dict:
    from backend.ballpark_seed_data import ensure_maltby_park

    park = ensure_maltby_park(db)
    return {
        "host_nation_id": _usa_nation_id(db),
        "host_ballpark_id": park.id,
        "host_recurrence": "advance",
    }


def _prior_edition_exists(db: Session, season: int) -> bool:
    found = db.scalar(
        select(Tournament.id).where(
            Tournament.family_key == FAMILY_KEY,
            Tournament.season < int(season),
        )
    )
    return found is not None


def _entry_count(db: Session, tournament_id: int) -> int:
    return int(
        db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.tournament_id == tournament_id))
        or 0
    )


def _recipe_count(db: Session, tournament_id: int) -> int:
    return int(
        db.scalar(select(func.count(BerthRecipe.id)).where(BerthRecipe.source_tournament_id == tournament_id)) or 0
    )


def _stage_has_games(db: Session, stage: TournamentStage) -> bool:
    found = db.scalar(select(TournamentGame.id).where(TournamentGame.stage_id == stage.id))
    return found is not None


def _wbl_events(db: Session, season: int) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament)
            .where(Tournament.family_key == FAMILY_KEY, Tournament.season == int(season))
            .order_by(Tournament.family_tier, Tournament.id)
        ).all()
    )


def _season_has_assembled_wbl(db: Session, season: int) -> bool:
    """True once any conference this year already has a field or games."""
    for event in _wbl_events(db, season):
        if _entry_count(db, event.id) > 0:
            return True
        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == event.id)
            .order_by(TournamentStage.stage_number)
        )
        if stage is not None and _stage_has_games(db, stage):
            return True
    return False


def _entry_nation_ids(db: Session, tournament: Tournament) -> list[int]:
    from backend.nation_ratings import nation_id_for_team

    entries = list(
        db.scalars(
            select(TournamentEntry)
            .where(TournamentEntry.tournament_id == tournament.id)
            .order_by(TournamentEntry.seed, TournamentEntry.id)
        ).all()
    )
    ordered: list[int] = []
    seen: set[int] = set()
    for entry in entries:
        team = db.get(Team, entry.team_id)
        nation_id = nation_id_for_team(db, team)
        if nation_id is None or nation_id in seen:
            continue
        seen.add(nation_id)
        ordered.append(nation_id)
    return ordered


def _band_size(tier: int) -> int:
    return BOTTOM_FIELD if tier >= 13 else CONFERENCE_SIZE


def _config_band_is_exclusive(tournament: Tournament, tier: int, claimed: set[int]) -> bool:
    """True when this empty rung already holds a full, non-overlapping snapshot."""
    nation_ids = configured_nation_ids(tournament)
    if len(nation_ids) != _band_size(tier):
        return False
    if len(set(nation_ids)) != len(nation_ids):
        return False
    return not any(nation_id in claimed for nation_id in nation_ids)


def sync_wbl_entry_config_from_entries(db: Session, tournament: Tournament) -> bool:
    """Write entry_config from the seated nations so the hub matches the table."""
    nation_ids = _entry_nation_ids(db, tournament)
    if not nation_ids:
        return False
    tier = int(tournament.family_tier or 1)
    wanted = _elo_entry_config(tier, nation_ids)
    if tournament.entry_config == wanted:
        return False
    tournament.entry_config = wanted
    flag_modified(tournament, "entry_config")
    return True


def _assign_year1_open_rungs(db: Session, season: int) -> bool:
    """Keep opening-day bands. Incomplete empty rungs take leftover nations only."""
    by_tier = {int(event.family_tier or 0): event for event in _wbl_events(db, season)}
    if not by_tier:
        return False
    changed = False
    claimed: set[int] = set()
    for tier in range(1, TIER_COUNT + 1):
        event = by_tier.get(tier)
        if event is None or _entry_count(db, event.id) == 0:
            continue
        if sync_wbl_entry_config_from_entries(db, event):
            changed = True
        claimed.update(_entry_nation_ids(db, event))

    needs_fill: list[tuple[int, Tournament]] = []
    for tier in range(1, TIER_COUNT + 1):
        event = by_tier.get(tier)
        if event is None or _entry_count(db, event.id) > 0:
            continue
        if _config_band_is_exclusive(event, tier, claimed):
            claimed.update(configured_nation_ids(event))
            continue
        needs_fill.append((tier, event))

    ranked: list[int] | None = None
    for tier, event in needs_fill:
        if ranked is None:
            ranked = _ranked_nation_ids(db)
        nation_ids = [nation_id for nation_id in ranked if nation_id not in claimed][:_band_size(tier)]
        wanted = _elo_entry_config(tier, nation_ids)
        if event.entry_config != wanted:
            event.entry_config = wanted
            flag_modified(event, "entry_config")
            changed = True
        claimed.update(nation_ids)
    return changed


def _drop_later_duplicate_entries(db: Session, tournament: Tournament) -> bool:
    """Drop a nation from this conference when an earlier rung already seated it."""
    from backend.nation_ratings import nation_id_for_team

    tier = int(tournament.family_tier or 99)
    seated: set[int] = set()
    for event in _wbl_events(db, int(tournament.season)):
        if int(event.family_tier or 99) >= tier:
            continue
        seated.update(_entry_nation_ids(db, event))
    entries = list(
        db.scalars(
            select(TournamentEntry)
            .where(TournamentEntry.tournament_id == tournament.id)
            .order_by(TournamentEntry.seed, TournamentEntry.id)
        ).all()
    )
    changed = False
    for entry in entries:
        team = db.get(Team, entry.team_id)
        nation_id = nation_id_for_team(db, team)
        if nation_id is None or nation_id in seated:
            db.delete(entry)
            changed = True
            continue
        seated.add(nation_id)
    if changed:
        db.flush()
    return changed


def assemble_wbl_entries(db: Session, tournament: Tournament) -> Tournament:
    """Seat one conference, then store that field on entry_config.

    Year 2+ still follows finish bands. A national team already seated in an
    earlier conference is not seated again.
    """
    if _entry_count(db, tournament.id) == 0:
        if _prior_edition_exists(db, int(tournament.season)):
            from backend.sim.tournament_engine import assemble_tournament_from_qualifiers

            assemble_tournament_from_qualifiers(db, tournament)
            _drop_later_duplicate_entries(db, tournament)
        else:
            from backend.sim.national_entries import assemble_national_entries

            assemble_national_entries(db, tournament)
    elif _prior_edition_exists(db, int(tournament.season)):
        _drop_later_duplicate_entries(db, tournament)
    sync_wbl_entry_config_from_entries(db, tournament)
    return tournament


def _rewrite_nation_id_in_config(config: dict | None, old_id: int, new_id: int) -> dict:
    next_config = copy.deepcopy(config) if config else {}
    groups = next_config.get("groups") or []
    if groups:
        rewritten = []
        for group in groups:
            ids = [
                int(new_id) if int(raw) == int(old_id) else int(raw)
                for raw in (group.get("nation_ids") or [])
            ]
            rewritten.append({**group, "nation_ids": ids})
        next_config["groups"] = rewritten
    if next_config.get("nation_ids"):
        next_config["nation_ids"] = [
            int(new_id) if int(raw) == int(old_id) else int(raw) for raw in next_config["nation_ids"]
        ]
    return next_config


def _replace_nation_in_conference(
    db: Session,
    tournament: Tournament,
    *,
    old_nation_id: int,
    new_nation_id: int,
) -> bool:
    """Swap one nation for another in config, entries, games, and sourced berths."""
    from backend.nation_ratings import apply_official_elo_snapshot, nation_id_for_team, rating_for_team
    from backend.sim.national_entries import get_or_create_national_team

    if int(old_nation_id) == int(new_nation_id):
        return False
    old_nation = db.get(Nation, int(old_nation_id))
    new_nation = db.get(Nation, int(new_nation_id))
    if old_nation is None or new_nation is None:
        return False
    old_team = get_or_create_national_team(db, old_nation)
    new_team = get_or_create_national_team(db, new_nation)
    if any(
        nation_id_for_team(db, db.get(Team, entry.team_id)) == int(new_nation_id)
        for entry in db.scalars(
            select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)
        ).all()
    ):
        return False

    changed = False
    next_config = _rewrite_nation_id_in_config(tournament.entry_config, old_nation_id, new_nation_id)
    if next_config != (tournament.entry_config or {}):
        tournament.entry_config = next_config
        flag_modified(tournament, "entry_config")
        changed = True

    for entry in db.scalars(
        select(TournamentEntry).where(
            TournamentEntry.tournament_id == tournament.id,
            TournamentEntry.team_id == old_team.id,
        )
    ).all():
        entry.team_id = new_team.id
        apply_official_elo_snapshot(entry, rating_for_team(db, new_team))
        changed = True

    stage_ids = list(
        db.scalars(select(TournamentStage.id).where(TournamentStage.tournament_id == tournament.id)).all()
    )
    if stage_ids:
        for row in db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id.in_(stage_ids))
        ).all():
            if row.home_team_id == old_team.id:
                row.home_team_id = new_team.id
                changed = True
            if row.away_team_id == old_team.id:
                row.away_team_id = new_team.id
                changed = True

    for game in db.scalars(select(Game).where(Game.tournament_id == tournament.id)).all():
        if game.home_team_id == old_team.id:
            game.home_team_id = new_team.id
            changed = True
        if game.away_team_id == old_team.id:
            game.away_team_id = new_team.id
            changed = True

    for spot in db.scalars(
        select(QualifierSpot).where(
            QualifierSpot.source_tournament_id == tournament.id,
            QualifierSpot.assigned_team_id == old_team.id,
        )
    ).all():
        spot.assigned_team_id = new_team.id
        changed = True

    return changed


def repair_wbl_duplicate_nations(
    db: Session,
    *,
    season: int | None = None,
    rng: random.Random | None = None,
) -> list[dict]:
    """Keep the earliest conference when one nation is on two entry lists.

    Config-only overlap does not count. A stale entry_config that still names a
    nation already seated elsewhere is left alone. Not called from seed or load.
    """
    year = int(season) if season is not None else wbl_backfill_season(db)
    events = _wbl_events(db, year)
    if not events:
        return []

    occurrences: dict[int, list[Tournament]] = {}
    for event in events:
        entry_ids = _entry_nation_ids(db, event)
        if not entry_ids:
            continue
        for nation_id in entry_ids:
            bucket = occurrences.setdefault(nation_id, [])
            if event not in bucket:
                bucket.append(event)

    slots: list[tuple[Tournament, int]] = []
    for nation_id, hosted in occurrences.items():
        hosted_sorted = sorted(hosted, key=lambda event: (int(event.family_tier or 99), event.id))
        if len(hosted_sorted) < 2:
            continue
        for later in hosted_sorted[1:]:
            slots.append((later, nation_id))
    if not slots:
        return []

    all_ids = [int(nation_id) for nation_id in db.scalars(select(Nation.id)).all()]
    missing = [nation_id for nation_id in all_ids if nation_id not in occurrences]
    picker = rng if rng is not None else random.Random()
    picker.shuffle(missing)

    swaps: list[dict] = []
    for (event, old_nation_id), new_nation_id in zip(slots, missing):
        if not _replace_nation_in_conference(
            db, event, old_nation_id=old_nation_id, new_nation_id=new_nation_id
        ):
            continue
        old_nation = db.get(Nation, old_nation_id)
        new_nation = db.get(Nation, new_nation_id)
        swaps.append(
            {
                "tournament_id": event.id,
                "tournament": event.name,
                "tier": event.family_tier,
                "removed": old_nation.name if old_nation is not None else old_nation_id,
                "added": new_nation.name if new_nation is not None else new_nation_id,
            }
        )

    if swaps:
        from backend.nation_ratings import rebuild_all_nation_ratings

        rebuild_all_nation_ratings(db)
        db.flush()
    return swaps


def movement_summary(tier: int) -> dict:
    """Plain-language promotion, stay, and relegation for the collection hub."""
    if tier >= 13:
        return {
            "promote": "Group winners promote to Big XII Tables XII",
            "stay": "Everyone else stays. Groups are redrawn at random each year",
            "relegate": "No level below Tables XIII",
        }
    if tier == 1:
        promote = "Places 1â€“4 stay (no table above)"
        relegate = "Places 9â€“12 relegate to Big XII Tables II"
    elif tier == 12:
        promote = "Places 1â€“4 promote to Big XII Tables XI"
        relegate = "Places 9â€“12 relegate to Big XII Tables XIII"
    else:
        promote = f"Places 1â€“4 promote to {conference_name(tier - 1)}"
        relegate = f"Places 9â€“12 relegate to {conference_name(tier + 1)}"
    return {
        "promote": promote,
        "stay": "Places 5â€“8 stay",
        "relegate": relegate,
    }


def _recipe_field(recipe, key: str, default=None):
    if isinstance(recipe, dict):
        return recipe.get(key, default)
    return getattr(recipe, key, default)


def _normalize_movement_recipes(recipes, tier: int) -> list:
    """Use authored berth recipes when present; else the ladder's finish-band defaults."""
    rows = list(recipes or [])
    if rows:
        return rows
    if 1 <= int(tier or 0) <= TIER_COUNT:
        return _movement_recipes(int(tier))
    return []


def _tier_from_series_key(series_key: str | None) -> int | None:
    """Map ``abbr:xii-{roman}`` / legacy ``abbr:wbl-{roman}`` onto a ladder tier."""
    if not series_key:
        return None
    text = str(series_key).strip().lower()
    for prefix in ("abbr:xii-", "abbr:wbl-"):
        if not text.startswith(prefix):
            continue
        roman = text[len(prefix) :].upper()
        try:
            return _ROMAN.index(roman) + 1
        except ValueError:
            return None
    return None


def movement_qualification_for_standing(
    *,
    tier: int,
    standing: int | None,
    recipes=None,
) -> list[dict]:
    """
    Project Big XII berth recipes into the same qualifications shape league
    standings use for — P / — R (SIM-476). Stay bands emit nothing.
    """
    place = int(standing or 0)
    current_tier = int(tier or 0)
    if place < 1 or not (1 <= current_tier <= TIER_COUNT):
        return []

    quals: list[dict] = []
    for recipe in _normalize_movement_recipes(recipes, current_tier):
        kind = (_recipe_field(recipe, "kind") or "").strip()
        target_tier = _tier_from_series_key(_recipe_field(recipe, "target_series_key"))
        notes = _recipe_field(recipe, "notes") or None
        spots = int(_recipe_field(recipe, "spots") or 0) or None
        recipe_id = _recipe_field(recipe, "id")

        if kind == "finish_band":
            place_from = int(_recipe_field(recipe, "place_from") or 0)
            place_to = int(_recipe_field(recipe, "place_to") or 0)
            if place_from < 1 or place_to < place_from or not (place_from <= place <= place_to):
                continue
            if target_tier is None or target_tier == current_tier:
                continue
            if target_tier < current_tier:
                quals.append(
                    {
                        "rule_id": recipe_id,
                        "rule_type": "top_n",
                        "spots": spots or (place_to - place_from + 1),
                        "category": "promotion",
                        "label": notes or "Promotion",
                        "standing": place,
                        "wildcard_slot": False,
                        "direct_playoff": False,
                    }
                )
            elif target_tier > current_tier:
                quals.append(
                    {
                        "rule_id": recipe_id,
                        "rule_type": "bottom_n",
                        "spots": spots or (place_to - place_from + 1),
                        "category": "relegation",
                        "label": notes or "Relegation",
                        "standing": place,
                        "wildcard_slot": False,
                        "direct_playoff": False,
                    }
                )
            continue

        if kind == "group_winners":
            if place != 1:
                continue
            if target_tier is None or target_tier == current_tier:
                continue
            if target_tier < current_tier:
                quals.append(
                    {
                        "rule_id": recipe_id,
                        "rule_type": "top_n",
                        "spots": spots or 1,
                        "category": "promotion",
                        "label": notes or "Promotion",
                        "standing": place,
                        "wildcard_slot": False,
                        "direct_playoff": False,
                    }
                )
    return quals



def normalize_family_key(family_key: str | None) -> str | None:
    """Map public slug ``bigxii`` onto storage key ``wbl``; pass other keys through."""
    key = (family_key or "").strip().lower()
    if not key:
        return None
    if key in FAMILY_KEY_ALIASES:
        return FAMILY_KEY
    return key


def family_directory_href(*, season: int | None = None) -> str:
    """Canonical family page path for calendar, sidebar, and directory links."""
    path = f"/tournaments/family/{FAMILY_PATH_KEY}"
    if season is not None:
        return f"{path}?season={int(season)}"
    return path


def _conference_stage(db: Session, tournament: Tournament) -> TournamentStage | None:
    return db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )


def _stage_ready_for_movement(db: Session, tournament: Tournament, stage: TournamentStage | None) -> bool:
    """True once the table can decide promo / stay / releg bands."""
    if stage is None:
        return False
    if (stage.status or "") == "complete" or (tournament.status or "") == "complete":
        return True
    return _stage_has_games(db, stage)


def _nation_ids_from_ordered_entries(db: Session, entries: list[TournamentEntry]) -> list[int]:
    from backend.nation_ratings import nation_id_for_team

    ordered: list[int] = []
    seen: set[int] = set()
    for entry in entries:
        team = db.get(Team, entry.team_id)
        nation_id = nation_id_for_team(db, team)
        if nation_id is None or nation_id in seen:
            continue
        seen.add(nation_id)
        ordered.append(nation_id)
    return ordered


def _annotate_moves(
    marks: list[dict],
    *,
    from_tier: int,
    to_tier: int,
    movement: str,
    from_name: str,
) -> list[dict]:
    return [
        {
            **mark,
            "from_tier": from_tier,
            "to_tier": to_tier,
            "from_conference": from_name,
            "to_conference": conference_name(to_tier),
            "movement": movement,
        }
        for mark in marks
    ]


def _movement_bands_for_event(db: Session, tournament: Tournament) -> dict:
    """Who promotes, stays, and relegates from one conference's current table."""
    from backend.sim.group_tiebreakers import resolve_group_standings_preview

    tier = int(tournament.family_tier or 0)
    rules = movement_summary(tier) if 1 <= tier <= 13 else {}
    empty = {
        "status": "pending",
        "promote": [],
        "stay": [],
        "relegate": [],
        "promote_count": 0,
        "stay_count": 0,
        "relegate_count": 0,
        "rules": rules,
    }
    if not (1 <= tier <= 13):
        return {**empty, "status": "empty"}

    stage = _conference_stage(db, tournament)
    if not _stage_ready_for_movement(db, tournament, stage):
        return empty

    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    if not entries:
        return {**empty, "status": "empty"}

    groups = list(
        db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id).order_by(TournamentGroup.id)
        ).all()
    )
    if not groups:
        return empty

    promote_ids: list[int] = []
    stay_ids: list[int] = []
    relegate_ids: list[int] = []

    if tier >= 13:
        for group in groups:
            ordered = resolve_group_standings_preview(db, stage, entries, group_id=group.id)
            nation_ids = _nation_ids_from_ordered_entries(db, ordered)
            if not nation_ids:
                continue
            promote_ids.append(nation_ids[0])
            stay_ids.extend(nation_ids[1:])
    else:
        ordered = resolve_group_standings_preview(db, stage, entries, group_id=groups[0].id)
        nation_ids = _nation_ids_from_ordered_entries(db, ordered)
        if not nation_ids:
            return empty
        top = nation_ids[0:4]
        mid = nation_ids[4:8]
        bottom = nation_ids[8:12]
        if tier == 1:
            stay_ids = top + mid
        else:
            promote_ids = top
            stay_ids = mid
        relegate_ids = bottom

    stage_complete = (stage.status or "") == "complete" or (tournament.status or "") == "complete"
    return {
        "status": "ready" if stage_complete else "projected",
        "promote": nation_mark_payloads(db, promote_ids),
        "stay": nation_mark_payloads(db, stay_ids),
        "relegate": nation_mark_payloads(db, relegate_ids),
        "promote_count": len(promote_ids),
        "stay_count": len(stay_ids),
        "relegate_count": len(relegate_ids),
        "rules": rules,
    }


def family_movement_report(db: Session, event_rows: list[dict], *, season: int | None) -> dict:
    """Family-level promo / stay / releg lists for the hub summary panel."""
    promoted: list[dict] = []
    stayed: list[dict] = []
    relegated: list[dict] = []
    statuses: list[str] = []
    by_tier: list[dict] = []

    sorted_rows = sorted(event_rows, key=lambda row: int(row.get("tier") or 0) or 99)
    for row in sorted_rows:
        bands = row.get("movement_bands") or {}
        statuses.append(bands.get("status") or "pending")
        tier = int(row.get("tier") or 0)
        from_name = row.get("name") or conference_name(tier)
        promote_tier = 12 if tier >= 13 else max(tier - 1, 1)
        promote_marks = _annotate_moves(
            bands.get("promote") or [],
            from_tier=tier,
            to_tier=promote_tier,
            movement="promoted",
            from_name=from_name,
        )
        stay_marks_raw = bands.get("stay") or []
        if tier >= 13 and stay_marks_raw and len(stay_marks_raw) > 24:
            stay_marks = [
                {
                    "name": f"{len(stay_marks_raw)} nations remain in {from_name}",
                    "display_name": f"{len(stay_marks_raw)} nations remain in {from_name}",
                    "is_summary": True,
                    "count": len(stay_marks_raw),
                    "from_tier": tier,
                    "to_tier": tier,
                    "from_conference": from_name,
                    "to_conference": from_name,
                    "movement": "stayed",
                }
            ]
        else:
            stay_marks = _annotate_moves(
                stay_marks_raw,
                from_tier=tier,
                to_tier=tier,
                movement="stayed",
                from_name=from_name,
            )
        relegate_marks = _annotate_moves(
            bands.get("relegate") or [],
            from_tier=tier,
            to_tier=min(tier + 1, TIER_COUNT),
            movement="relegated",
            from_name=from_name,
        )
        promoted.extend(promote_marks)
        stayed.extend(stay_marks)
        relegated.extend(relegate_marks)
        if tier >= 1:
            by_tier.append(
                {
                    "tier": tier,
                    "name": from_name,
                    "abbreviation": row.get("abbreviation") or conference_abbreviation(tier),
                    "status": bands.get("status") or "pending",
                    "tournament_id": row.get("id"),
                    "promote": promote_marks,
                    "stay": stay_marks,
                    "relegate": relegate_marks,
                    "promote_count": len(promote_marks),
                    "stay_count": sum(
                        int(mark.get("count") or 1) if mark.get("is_summary") else 1
                        for mark in stay_marks
                    ),
                    "relegate_count": len(relegate_marks),
                    "rules": bands.get("rules") or (movement_summary(tier) if 1 <= tier <= 13 else {}),
                }
            )

    if any(status == "ready" for status in statuses):
        band_status = "ready"
    elif any(status == "projected" for status in statuses):
        band_status = "projected"
    elif any(status == "empty" for status in statuses):
        band_status = "empty"
    else:
        band_status = "pending"

    next_season = int(season) + 1 if season is not None else None
    next_seated = False
    if next_season is not None:
        next_seated = any(
            (_entry_nation_ids(db, event) or configured_nation_ids(event))
            for event in _wbl_events(db, next_season)
        )

    if band_status == "pending":
        state = "pending"
        message = "Finish bands fill after tables are played. No promo / releg results yet."
        target_season = None
    elif band_status == "projected":
        state = "projected"
        message = "Projected from current tables. Final bands lock when each table completes."
        target_season = None
    elif band_status == "empty" or (not promoted and not relegated and not stayed):
        state = "empty"
        message = "No movements this season."
        target_season = None
    elif next_seated:
        state = "applied"
        message = f"Movements applied into the {next_season} tables."
        target_season = next_season
    else:
        # Tables are ready; next edition not seated yet → still reviewable as projected.
        state = "projected"
        message = (
            f"Projected from {season} finish bands (next year not seated yet)."
            if season is not None
            else "Projected from finish bands (next year not seated yet)."
        )
        target_season = None

    return {
        # status = finish-band readiness (pending/projected/ready/empty)
        "status": band_status,
        # state = UI summary mode (pending/projected/applied/empty)
        "state": state,
        "source_season": season,
        "target_season": target_season,
        "season": season,
        "message": message,
        "promoted": promoted,
        "stayed": stayed,
        "relegated": relegated,
        "promoted_count": len(promoted),
        "stayed_count": sum(
            int(row.get("count") or 1) if row.get("is_summary") else 1 for row in stayed
        ),
        "relegated_count": len(relegated),
        # SIM-448: per-conference blocks for accordion / stacked UI (tier 1 → 13).
        "by_tier": by_tier,
    }



def conference_i_table_leader_entry(
    db: Session, tournament: Tournament, *, allow_simulation: bool = False
) -> TournamentEntry | None:
    """First place on Tables I's table. That nation is the year champion."""
    if (getattr(tournament, "family_key", None) or "") != FAMILY_KEY:
        return None
    if int(getattr(tournament, "family_tier", 0) or 0) != 1:
        return None
    stage = db.scalar(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        return None
    if (stage.status or "") != "complete" and (tournament.status or "") != "complete":
        return None
    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    if not entries:
        return None
    group_ids = sorted({entry.group_id for entry in entries if entry.group_id is not None})
    if not group_ids:
        return None
    from backend.sim.group_tiebreakers import resolve_group_standings, resolve_group_standings_preview

    if allow_simulation:
        ordered = resolve_group_standings(db, stage, entries, group_id=group_ids[0])
    else:
        ordered = resolve_group_standings_preview(db, stage, entries, group_id=group_ids[0])
    return ordered[0] if ordered else None


def crown_conference_i_table_champion(db: Session, tournament: Tournament) -> TournamentEntry | None:
    """Persist Tables I's table leader as champion so titles and almanac see it."""
    leader = conference_i_table_leader_entry(db, tournament, allow_simulation=True)
    if leader is None:
        return None
    if leader.status != "champion":
        leader.status = "champion"
        db.flush()
    return leader


def _family_status(rows: list[dict]) -> str:
    """Rollup: in progress if any conference is; complete only when every row is."""
    statuses = [(row.get("status") or "upcoming") for row in rows]
    if any(status == "in_progress" for status in statuses):
        return "in_progress"
    if statuses and all(status == "complete" for status in statuses):
        return "complete"
    return "upcoming"


def _default_family_hub_season(db: Session, family_key: str, seasons: list[int]) -> int | None:
    """Pick the ladder year to show when the client omits ``season``.

    Newest rows are often empty next-year shells. Prefer an in-progress year,
    then the live world season when it has family events, then the latest year
    that already has entrants, and only then ``max(season)``.
    """
    if not seasons:
        return None
    year_set = {int(year) for year in seasons}
    in_progress = db.scalar(
        select(Tournament.season)
        .where(Tournament.family_key == family_key, Tournament.status == "in_progress")
        .order_by(Tournament.season.desc())
        .limit(1)
    )
    if in_progress is not None and int(in_progress) in year_set:
        return int(in_progress)

    # Column-only read avoids loading newer CurrentSeasonState fields that an
    # older on-disk schema may not have yet.
    world_season_raw = db.scalar(select(CurrentSeasonState.season).where(CurrentSeasonState.id == 1))
    if world_season_raw is not None and int(world_season_raw) in year_set:
        world_season = int(world_season_raw)
        world_has_field = db.scalar(
            select(func.count(TournamentEntry.id))
            .select_from(TournamentEntry)
            .join(Tournament, Tournament.id == TournamentEntry.tournament_id)
            .where(Tournament.family_key == family_key, Tournament.season == world_season)
        )
        if world_has_field:
            return world_season
        world_started = db.scalar(
            select(Tournament.id)
            .where(
                Tournament.family_key == family_key,
                Tournament.season == world_season,
                Tournament.status != "upcoming",
            )
            .limit(1)
        )
        if world_started is not None:
            return world_season

    for year in seasons:
        season_year = int(year)
        has_field = db.scalar(
            select(func.count(TournamentEntry.id))
            .select_from(TournamentEntry)
            .join(Tournament, Tournament.id == TournamentEntry.tournament_id)
            .where(Tournament.family_key == family_key, Tournament.season == season_year)
        )
        if has_field:
            return season_year
    return int(seasons[0])


def family_hub_payload(db: Session, family_key: str, *, season: int | None = None) -> dict | None:
    """Collection hub for one ladder. None when the family key is unknown."""
    requested = (family_key or "").strip().lower()
    resolved = normalize_family_key(requested)
    if not resolved:
        return None
    is_big_xii = resolved == FAMILY_KEY and requested in FAMILY_KEY_ALIASES

    seasons = list(
        db.scalars(
            select(Tournament.season)
            .where(Tournament.family_key == resolved)
            .distinct()
            .order_by(Tournament.season.desc())
        ).all()
    )
    # Unknown non–Big XII keys 404. Big XII may still render an empty hub.
    if not seasons and not is_big_xii:
        return None

    chosen = (
        int(season)
        if season is not None
        else _default_family_hub_season(db, resolved, [int(year) for year in seasons])
    )
    events: list[Tournament] = []
    if chosen is not None:
        events = list(
            db.scalars(
                select(Tournament)
                .where(Tournament.family_key == resolved, Tournament.season == chosen)
                .order_by(Tournament.family_tier, Tournament.id)
            ).all()
        )
    from backend.tournament_host_selection import host_payload_fields

    host = host_payload_fields(db, events[0]) if events else {}
    rows = []
    for event in events:
        tier = int(event.family_tier or 0)
        entrants = _entry_count(db, event.id)
        # SIM-526: brand at read time so stale DB "Conference" names never hit the hub.
        event_name = (
            conference_name(tier)
            if is_big_xii and 1 <= tier <= TIER_COUNT
            else tournament_display_name(event)
        )
        row = {
            "id": event.id,
            "tier": tier,
            "name": event_name,
            "abbreviation": event.abbreviation,
            "season": event.season,
            "phase": event.phase,
            "status": event.status,
            "field_size": BOTTOM_FIELD if tier >= 13 else CONFERENCE_SIZE,
            "entrants": entrants,
            "movement": movement_summary(tier) if 1 <= tier <= 13 else {},
        }
        if is_big_xii:
            row.update(event_logo_fields(event))
            row["nations"] = nation_mark_payloads(db, configured_nation_ids(event))
            row["movement_bands"] = _movement_bands_for_event(db, event)
        rows.append(row)
    title = FAMILY_NAME if is_big_xii else resolved
    champion = None
    conference_i = next((event for event in events if int(event.family_tier or 0) == 1), None)
    if conference_i is not None:
        from backend.serializers import _champion_team_dict
        from backend.tournament_champions import tournament_champion_team

        team = tournament_champion_team(db, conference_i.id)
        if team is not None:
            champion = _champion_team_dict(team, season=int(conference_i.season))
    public_key = FAMILY_PATH_KEY if is_big_xii else resolved
    payload = {
        "family_key": public_key,
        "storage_family_key": resolved,
        "name": title,
        "display_name": title,
        "status": _family_status(rows),
        "champion": champion,
        "season": chosen,
        "seasons": [int(year) for year in seasons],
        "schedule_kind": "family",
        "host": host,
        "gac_berth": False,
        "events": rows,
    }
    if is_big_xii:
        payload["abbreviation"] = FAMILY_LOGO_ABBR
        payload.update(family_logo_fields())
        movement = family_movement_report(db, rows, season=chosen)
        # SIM-448: keep a finished year's promo/releg visible all year — if this
        # season's bands are still pending/empty, fall back to the latest prior
        # season that already has finish bands.
        if (
            movement.get("status") in {"pending", "empty"}
            and not (movement.get("by_tier") or [])
            and seasons
        ):
            for prior in seasons:
                prior_year = int(prior)
                if chosen is not None and prior_year == int(chosen):
                    continue
                prior_events = list(
                    db.scalars(
                        select(Tournament)
                        .where(Tournament.family_key == resolved, Tournament.season == prior_year)
                        .order_by(Tournament.family_tier, Tournament.id)
                    ).all()
                )
                if not prior_events:
                    continue
                prior_rows = []
                for event in prior_events:
                    tier = int(event.family_tier or 0)
                    prior_rows.append(
                        {
                            "id": event.id,
                            "tier": tier,
                            "name": event.name,
                            "abbreviation": event.abbreviation,
                            "movement_bands": _movement_bands_for_event(db, event),
                        }
                    )
                prior_report = family_movement_report(db, prior_rows, season=prior_year)
                if prior_report.get("status") not in {"pending", "empty"} or (
                    prior_report.get("by_tier")
                    and any(
                        (block.get("promote") or block.get("stay") or block.get("relegate"))
                        for block in prior_report["by_tier"]
                    )
                ):
                    movement = {
                        **prior_report,
                        "display_season": prior_year,
                        "message": prior_report.get("message")
                        or f"Showing {prior_year} finish bands (kept for the rest of the year).",
                    }
                    break
        payload["movement_report"] = movement
        payload["directory_href"] = family_directory_href(season=chosen)
    return payload


def wbl_has_started(db: Session) -> bool:
    """True once any Big XII event exists. The nav uses this to omit the link."""
    found = db.scalar(select(Tournament.id).where(Tournament.family_key == FAMILY_KEY).limit(1))
    return found is not None


def reconcile_wbl_opt_in(db: Session) -> bool:
    """Return whether Big XII is on.

    A null flag means the commissioner has not chosen yet. Worlds that already
    have ``family_key=wbl`` events stay on. Everyone else stays off.
    """
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return False
    if meta.wbl_enabled is None:
        meta.wbl_enabled = wbl_has_started(db)
        db.flush()
    return bool(meta.wbl_enabled)


def wbl_status_payload(db: Session, *, season: int | None = None) -> dict:
    """Flag, whether a ladder exists, and the next season an opt-in would seat."""
    enabled = reconcile_wbl_opt_in(db)
    eligible = int(season) if season is not None else wbl_backfill_season(db)
    return {
        "wbl_enabled": enabled,
        "wbl_started": wbl_has_started(db),
        "wbl_season": eligible,
    }


def apply_wbl_settings(db: Session, *, enabled: bool | None = None) -> dict:
    """Save the world-rules checkbox.

    Turning on seats the next eligible season (this year if International Phase I
    has not started, otherwise next year). Turning off stops future editions and
    leaves an in-progress year in place.
    """
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="Worldwide Federation", kind="save")
        db.add(meta)
        db.flush()
    if enabled is not None:
        meta.wbl_enabled = bool(enabled)
        db.flush()
    elif meta.wbl_enabled is None:
        reconcile_wbl_opt_in(db)
    season = None
    if meta.wbl_enabled:
        season = wbl_backfill_season(db)
        ensure_wbl_ladder(db, start_season=season)
    return wbl_status_payload(db, season=season)


def sync_wbl_ladder(db: Session, *, start_season: int | None = None) -> bool:
    """Repair or create the ladder only when the world has opted in.

    Returns True when the flag was resolved or the ladder rows changed. While
    the flag is off and no events exist, this does not create conferences.
    """
    meta = db.get(WorldMeta, 1)
    wrote_flag = meta is not None and meta.wbl_enabled is None
    if not reconcile_wbl_opt_in(db):
        return wrote_flag
    return bool(ensure_wbl_ladder(db, start_season=start_season)) or wrote_flag


def ensure_wbl_ladder(db: Session, *, start_season: int | None = None) -> bool:
    """Create or repair the 13-event ladder for one season. No GAC spot.

    No-ops while Big XII is off. Does not delete an edition that already exists.
    """
    if not reconcile_wbl_opt_in(db):
        return False
    season = int(start_season) if start_season is not None else wbl_backfill_season(db)
    changed = False
    first_edition = not _prior_edition_exists(db, season)
    field_locked = _season_has_assembled_wbl(db, season)
    # One Elo cut, taken only when this season's ladder does not exist yet.
    opening_bands = (
        partition_ranked_ids(_ranked_nation_ids(db))
        if first_edition and not _wbl_events(db, season)
        else {}
    )
    host = _host_fields(db)

    from backend.creation import create_tournament_from_payload
    from backend.tournament_host_selection import apply_host_payload

    for tier in range(1, TIER_COUNT + 1):
        abbreviation = conference_abbreviation(tier)
        legacy_abbreviation = legacy_conference_abbreviation(tier)
        existing = db.scalar(
            select(Tournament).where(
                Tournament.season == season,
                Tournament.abbreviation == abbreviation,
            )
        )
        if existing is None:
            existing = db.scalar(
                select(Tournament).where(
                    Tournament.season == season,
                    Tournament.abbreviation == legacy_abbreviation,
                )
            )
        if existing is None:
            existing = db.scalar(
                select(Tournament).where(
                    Tournament.season == season,
                    Tournament.family_key == FAMILY_KEY,
                    Tournament.family_tier == tier,
                    Tournament.abbreviation.in_((abbreviation, legacy_abbreviation)),
                )
            )
        if existing is not None and (existing.abbreviation or "").strip() != abbreviation:
            existing.abbreviation = abbreviation
            changed = True
        if existing is None:
            payload = {
                "name": conference_name(tier),
                "abbreviation": abbreviation,
                "type": "wbl",
                "team_source": "national",
                "season": season,
                "phase": "intl_phase_i",
                "status": "upcoming",
                "is_recurring": True,
                "recurrence_years": 1,
                "family_key": FAMILY_KEY,
                "family_tier": tier,
                "rule_pack": dict(WBL_RULE_PACK),
                "entry_config": _elo_entry_config(tier, opening_bands.get(tier) or [])
                if opening_bands
                else {"source": "qualifiers"},
                "stages": [_stage_payload(tier)],
                "berth_recipes": _movement_recipes(tier),
                **host,
            }
            create_tournament_from_payload(db, payload)
            changed = True
            continue

        if existing.family_key != FAMILY_KEY or existing.family_tier != tier:
            existing.family_key = FAMILY_KEY
            existing.family_tier = tier
            changed = True
        if (existing.phase or "") != "intl_phase_i":
            existing.phase = "intl_phase_i"
            changed = True
        if existing.team_source != "national":
            existing.team_source = "national"
            changed = True
        if not existing.is_recurring or existing.recurrence_years != 1:
            existing.is_recurring = True
            existing.recurrence_years = 1
            changed = True
        if existing.rule_pack != WBL_RULE_PACK:
            existing.rule_pack = dict(WBL_RULE_PACK)
            changed = True
        if existing.name != conference_name(tier):
            existing.name = conference_name(tier)
            changed = True
        before_park = existing.host_ballpark_id
        before_nation = existing.host_nation_id
        apply_host_payload(db, existing, host)
        if existing.host_ballpark_id != before_park or existing.host_nation_id != before_nation:
            changed = True

        if _entry_count(db, existing.id) > 0:
            if sync_wbl_entry_config_from_entries(db, existing):
                changed = True
        elif not first_edition and not field_locked:
            wanted = {"source": "qualifiers"}
            if existing.entry_config != wanted:
                existing.entry_config = wanted
                changed = True

        stage = db.scalar(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == existing.id)
            .order_by(TournamentStage.stage_number)
        )
        expected_stage = _stage_payload(tier)
        if stage is not None:
            # SIM-526: always refresh display names (Conference → Table), even mid-slate.
            if stage.name != expected_stage["name"]:
                stage.name = expected_stage["name"]
                changed = True
            if not _stage_has_games(db, stage):
                if stage.format != "round_robin" or stage.config != expected_stage["config"]:
                    stage.format = "round_robin"
                    stage.config = expected_stage["config"]
                    flag_modified(stage, "config")
                    changed = True
            elif tier < 13:
                # Rename legacy "Conference" group rows without reshuffling a live table.
                for group in db.scalars(
                    select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)
                ).all():
                    if (group.name or "") == "Conference":
                        group.name = "Table"
                        changed = True
                config = dict(stage.config or {})
                config_changed = False
                if config.get("group_name") == "Conference":
                    config["group_name"] = "Table"
                    config_changed = True
                groups_cfg = config.get("groups")
                if isinstance(groups_cfg, list):
                    new_groups = []
                    rewritten = False
                    for row in groups_cfg:
                        if isinstance(row, dict) and row.get("name") == "Conference":
                            new_groups.append({**row, "name": "Table"})
                            rewritten = True
                        else:
                            new_groups.append(row)
                    if rewritten:
                        config["groups"] = new_groups
                        config_changed = True
                if config_changed:
                    stage.config = config
                    flag_modified(stage, "config")
                    changed = True

        from backend.berth_recipes import sync_berth_recipes

        if _recipe_count(db, existing.id) == 0:
            sync_berth_recipes(db, existing, _movement_recipes(tier))
            changed = True
        else:
            # SIM-526 pass 3: refresh leftover Conference notes on existing recipes/spots.
            for recipe in db.scalars(
                select(BerthRecipe).where(BerthRecipe.source_tournament_id == existing.id)
            ).all():
                branded = rewrite_legacy_brand_text(recipe.notes)
                if branded != recipe.notes:
                    recipe.notes = branded
                    changed = True
            for spot in db.scalars(
                select(QualifierSpot).where(QualifierSpot.source_tournament_id == existing.id)
            ).all():
                branded = rewrite_legacy_brand_text(spot.notes)
                if branded != spot.notes:
                    spot.notes = branded
                    changed = True

    if first_edition and _assign_year1_open_rungs(db, season):
        changed = True

    conference_i = db.scalar(
        select(Tournament).where(
            Tournament.family_key == FAMILY_KEY,
            Tournament.season == season,
            Tournament.family_tier == 1,
        )
    )
    if conference_i is not None:
        leader = conference_i_table_leader_entry(db, conference_i, allow_simulation=False)
        if leader is not None and leader.status != "champion":
            crown_conference_i_table_champion(db, conference_i)
            changed = True

    db.flush()
    return changed


def ensure_wbl_host_is_maltby(db: Session, tournament: Tournament) -> bool:
    """Point one event at Maltby Park when the repair left the host blank."""
    if tournament.host_ballpark_id is None:
        return False
    park = db.get(Ballpark, tournament.host_ballpark_id)
    return park is not None and park.name == "Maltby Park" and park.city == "Monroe"
