from __future__ import annotations

"""
FILE GUIDE — team profile page data
===================================
What this file does:
    Assembles the rich team profile view: header info, trophy case, league and
    tournament history, franchise timeline, awards/HOF hooks, commissioner-authored
    rivals, and stat boxes tailored for club vs national teams (SIM-244 history dashboard).

Who calls it:
    teams API router when loading a single team's profile page.

Key concepts:
    - Trophy categories: preseason, league, playoffs, GAC, regional, World Cup, WBC.
    - National profiles emphasize international tournament finishes.
"""

from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata
from pathlib import Path

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.awards import list_team_awards
from backend.franchise_events import events_for_team
from backend.hall_of_fame import list_hof_for_team
from backend.retired_numbers import retired_numbers_block
from backend.rivalries import rivals_block
from backend.legacy_ranking import final_stage_for_tournament
from backend.models import (
    CurrentSeasonState,
    Game,
    League,
    LeagueSeasonAlmanac,
    Nation,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentEntry,
    TournamentStage,
    WorldMeta,
)
from backend.serializers import (
    _lookup_national_team_id,
    _national_team_id_by_name,
    league_payload,
    structure_lookups,
    team_payload,
    team_structure_fields,
)
from backend.team_records import (
    build_intl_career_record,
    build_intl_record_lookup,
    build_team_record_lookup,
    current_team_record,
    resolve_season,
)
from backend.team_scope import is_national_team
from backend.tournament_history import placement_rank, tournament_team_result_label
from backend.wbl import (
    FAMILY_KEY,
    FAMILY_PATH_KEY,
    conference_name,
    conference_roman,
    conference_short_name,
    wbl_has_started,
)


def _win_pct(wins: int, losses: int) -> float:
    return round(wins / max(wins + losses, 1), 3)


def _big_xii_world_on(db: Session) -> bool:
    """True when Big XII should surface on team pages (flag on, or ladder already exists)."""
    meta = db.get(WorldMeta, 1)
    if meta is None:
        return wbl_has_started(db)
    if meta.wbl_enabled is None:
        return wbl_has_started(db)
    return bool(meta.wbl_enabled)


def _tier_payload(tier: int) -> dict:
    return {
        "tier": tier,
        "roman": conference_roman(tier),
        "label": conference_name(tier),
        "short_label": conference_short_name(tier),
    }


def _big_xii_levels(db: Session, team_id: int, *, season: int) -> dict | None:
    """Current + historically best Big XII tier for one team, or None when hidden.

    Tier 1 (Tables I) is best. Hide when the world flag is off or the team
    has never entered a ``family_key=wbl`` event.
    """
    if not _big_xii_world_on(db):
        return None

    rows = db.execute(
        select(Tournament.season, Tournament.family_tier)
        .join(TournamentEntry, TournamentEntry.tournament_id == Tournament.id)
        .where(
            TournamentEntry.team_id == team_id,
            Tournament.family_key == FAMILY_KEY,
        )
    ).all()

    tiers_by_season: dict[int, int] = {}
    for row_season, family_tier in rows:
        tier = int(family_tier or 0)
        if tier < 1:
            continue
        existing = tiers_by_season.get(int(row_season))
        if existing is None or tier < existing:
            tiers_by_season[int(row_season)] = tier

    if not tiers_by_season:
        return None

    max_tier = min(tiers_by_season.values())
    current_tier = tiers_by_season.get(int(season))
    current = _tier_payload(current_tier) if current_tier is not None else None
    best = _tier_payload(max_tier)
    if current is not None:
        display = f"{current['short_label']} (max {best['short_label']})"
    else:
        display = f"max {best['short_label']}"

    return {
        "current": current,
        "max": best,
        "display": display,
        "family_path_key": FAMILY_PATH_KEY,
        "family_href": f"/tournaments/family/{FAMILY_PATH_KEY}",
    }


def _title_or_best(*, count: int, trophies: list[dict], best: dict | None, label: str) -> dict:
    if count:
        seasons = [t.get("season") for t in trophies if t.get("season")]
        display = f"{count} ({max(seasons)})" if seasons else str(count)
        return {"count": count, "display": display, "trophies": trophies, "label": label}
    if best:
        return {
            "count": 0,
            "display": best["display"],
            "best_finish": best,
            "label": label,
        }
    return {"count": 0, "display": "—", "label": label}


def _tournament_category(tournament: Tournament) -> str:
    abbr = (tournament.abbreviation or "").upper()
    phase = tournament.phase or ""
    if abbr == "WC":
        return "world_cup"
    if abbr == "WBC":
        return "wbc"
    if tournament.type == "gac" or tournament.type == "postseason_ii":
        return "gac"
    if tournament.type == "postseason_i":
        return "league_playoffs"
    if phase.startswith("preseason"):
        return "preseason"
    if tournament.type == "international" or tournament.team_source == "national":
        return "regional"
    return "other"


def _club_game_record(
    db: Session,
    *,
    team_id: int,
    season: int | None = None,
    scope: str = "all",
    tournament_id: int | None = None,
    league_id: int | None = None,
) -> dict:
    """Build an official club W-L record for a specific profile scope."""
    wins = 0
    losses = 0
    query = select(Game).where(
        Game.status == "final",
        or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
    )
    if season is not None:
        query = query.where(Game.season == season)
    if tournament_id is not None:
        query = query.where(Game.tournament_id == tournament_id)
    if league_id is not None:
        query = query.where(Game.league_id == league_id)
    if scope == "league":
        query = query.where(
            Game.game_type == "regular",
            Game.tournament_id.is_(None),
        )
    elif scope == "nonleague":
        query = query.where(
            Game.game_type.in_(("tournament", "tiebreaker")),
            Game.tournament_id.is_not(None),
        )

    for game in db.scalars(query):
        if game.game_type in {"exhibition", "showcase"}:
            continue
        home_score = game.home_score or 0
        away_score = game.away_score or 0
        if home_score == away_score:
            continue
        if game.home_team_id == team_id:
            if home_score > away_score:
                wins += 1
            else:
                losses += 1
        elif game.away_team_id == team_id:
            if away_score > home_score:
                wins += 1
            else:
                losses += 1
    return {"wins": wins, "losses": losses, "win_pct": _win_pct(wins, losses)}


def _club_current_event_record(db: Session, *, team_id: int, season: int) -> dict:
    latest = db.scalar(
        select(Game)
        .where(
            Game.season == season,
            Game.status == "final",
            or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
        )
        .order_by(Game.date.desc(), Game.id.desc())
    )
    if latest is None:
        return {"wins": 0, "losses": 0, "win_pct": 0.0}
    if latest.tournament_id is not None:
        return _club_game_record(
            db,
            team_id=team_id,
            season=season,
            tournament_id=latest.tournament_id,
        )
    if latest.game_type == "regular" and latest.league_id is not None:
        return _club_game_record(
            db,
            team_id=team_id,
            season=season,
            league_id=latest.league_id,
            scope="league",
        )
    return _club_game_record(db, team_id=team_id, season=season)


def _division_title_count(db: Session, *, team_id: int) -> int:
    """Count end-of-season almanacs where the team won a division."""
    count = 0
    for snapshot in db.scalars(select(LeagueSeasonAlmanac).order_by(LeagueSeasonAlmanac.season)).all():
        standings = (snapshot.payload or {}).get("standings")
        if not isinstance(standings, list):
            continue
        by_division: dict[int, list[dict]] = defaultdict(list)
        for row in standings:
            division_id = row.get("division_id")
            if isinstance(division_id, int):
                by_division[division_id].append(row)
        for division_rows in by_division.values():
            valid = [row for row in division_rows if isinstance(row.get("final_standing"), int)]
            if not valid:
                continue
            winner = min(valid, key=lambda row: row["final_standing"])
            team = winner.get("team") or {}
            winner_team_id = team.get("id") if isinstance(team, dict) else None
            if winner_team_id is None:
                winner_team_id = winner.get("id") or winner.get("team_id")
            if int(winner_team_id or 0) == team_id:
                count += 1
    return count


def _trophy_image_slug(name: str | None) -> str:
    # Strip trademark marks before NFKD: compatibility normalization would
    # otherwise decompose "™" into "TM" and produce "the_eurotm" for the
    # on-disk filename ``the_euro™.png``.
    text = str(name or "").strip().replace("™", "").replace("®", "")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    aliases = {
        "gac": "global_assembly_of_champions",
        "global_assembly_of_champions": "global_assembly_of_champions",
        "wbc": "world_baseball_classic",
        "copa_amrica": "copa_america",
        "copa_america": "copa_america",
        "asian_club_cup": "asia_club_cup",
        "asia_club_cup": "asia_club_cup",
        "euro": "the_euro",
        "the_euro": "the_euro",
        "the_euro_tm": "the_euro",
        "the_eurotm": "the_euro",
        "african_cup_of_nations": "african_cup_of_nations",
        "american_cup": "american_cup",
        "asia_cup": "asia_cup",
        "gold_cup": "gold_cup",
        "worldwide_fight": "worldwide_fight",
        "big_xii": "big_xii",
        "world_cup": "world_cup",
        "olympics": "olympics",
    }
    return aliases.get(text, text)


def _trophy_image_path(
    *,
    category: str,
    phase: str | None = None,
    tournament_name: str | None = None,
    abbreviation: str | None = None,
) -> str:
    """Resolve named trophy art, with category generics as fallbacks."""
    del phase
    trophy_dir = Path(__file__).resolve().parents[1] / "static" / "logos" / "trophies"

    candidates: list[str] = []
    for name in (tournament_name, abbreviation):
        slug = _trophy_image_slug(name)
        if slug:
            if slug == "the_euro":
                # The Euro art file is named with a trademark character.
                candidates.append("the_euro™.png")
            candidates.append(f"{slug}.png")

    if category == "league_playoffs":
        candidates.append("league_playoffs.png")
    elif category == "table_champion":
        candidates.append("league_table.png")
    elif category == "gac":
        candidates.append("global_assembly_of_champions.png")

    for filename in candidates:
        if (trophy_dir / filename).is_file():
            return f"/static/logos/trophies/{filename}"

    fallback = (
        "league_playoffs.png"
        if category == "league_playoffs"
        else "league_table.png"
        if category == "table_champion"
        else "global_assembly_of_champions.png"
        if category == "gac"
        else "league_table.png"
    )
    return f"/static/logos/trophies/{fallback}"


def _placement_label(
    db: Session,
    *,
    team_id: int,
    tournament: Tournament,
    entry: TournamentEntry,
    stage: TournamentStage,
) -> str:
    return tournament_team_result_label(
        db,
        team_id=team_id,
        tournament=tournament,
        entry=entry,
        stage=stage,
    )


def _won_current_season_table(db: Session, team: Team, season: int) -> bool:
    """True if the club tops its division this season and the league stage is over.

    Season-end archiving into TeamSeasonHistory only happens at offseason, so
    mid-postseason the freshly-won table title has no history row yet.
    """
    if team.division_id is None:
        return False
    state = db.get(CurrentSeasonState, 1)
    if state is None or state.season != season:
        return False
    from backend.sim.season_schedule import is_after_league_row

    if not is_after_league_row(db, state):
        return False

    rivals = db.scalars(select(Team).where(Team.division_id == team.division_id)).all()
    lookup = build_team_record_lookup(
        db, season=season, league_id=team.league_id, team_ids={rival.id for rival in rivals}
    )
    records = [(rival, *lookup.get(rival.id, (0, 0))) for rival in rivals]
    records.sort(key=lambda row: (-row[1], row[2], row[0].name, row[0].nick_name or ""))
    return bool(records) and records[0][0].id == team.id


def _best_finish(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    ranked = sorted(rows, key=lambda row: (row.get("rank") or 999, -(row.get("season") or 0)))
    best = ranked[0]
    season = best.get("season")
    label = best.get("placement") or best.get("label") or "Participant"
    return {"display": f"{label} '{str(season)[-2:]}" if season else label, "season": season, "placement": label}


@dataclass
class _TrophyRow:
    season: int
    tournament_id: int
    tournament_name: str
    abbreviation: str | None
    category: str
    label: str
    type: str
    phase: str | None


def build_team_profile(db: Session, team_id: int) -> dict | None:
    """Build the full team profile payload for the API, or None if team missing."""
    cached = db.info.get("team_profiles")
    if isinstance(cached, dict) and team_id in cached:
        return cached[team_id]
    team = db.get(Team, team_id)
    if team is None:
        return None

    season = resolve_season(db)
    league = db.get(League, team.league_id) if team.league_id else None
    national = is_national_team(team)

    wins, losses = current_team_record(db, team, season=season)
    team.wins, team.losses = wins, losses

    division_lookup, subleague_lookup = structure_lookups(db, [team])
    structure = team_structure_fields(team, division_lookup=division_lookup, subleague_lookup=subleague_lookup)

    history = db.scalars(
        select(TeamSeasonHistory)
        .where(
            TeamSeasonHistory.team_id == team_id,
        )
        .order_by(TeamSeasonHistory.season.desc())
    ).all()
    career_wins = sum(row.wins for row in history) + wins
    career_losses = sum(row.losses for row in history) + losses

    nation = None
    if team.country:
        country_key = team.country.strip().lower()
        nation = db.scalar(select(Nation).where(Nation.name == team.country))
        if nation is None:
            nation = next(
                (
                    row
                    for row in db.scalars(select(Nation)).all()
                    if (row.name or "").strip().lower() == country_key
                ),
                None,
            )
    country_team_id = None
    if team.country:
        country_team_id = _lookup_national_team_id(_national_team_id_by_name(db), team.country)
    if national:
        country_team_id = team_id

    entries = db.execute(
        select(TournamentEntry, Tournament, TournamentStage)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .join(Tournament, Tournament.id == TournamentEntry.tournament_id)
        .where(TournamentEntry.team_id == team_id)
        .order_by(Tournament.season.desc(), Tournament.id.desc())
    ).all()

    # A team has one entry per stage; represent each tournament by its deepest
    # stage, preferring champion status within that stage.
    def _entry_priority(row) -> tuple[int, int]:
        entry, _, stage = row
        return (stage.stage_number or 0, 1 if entry.status == "champion" else 0)

    best_by_tournament: dict[int, tuple] = {}
    for row in entries:
        _, tournament, _ = row
        current = best_by_tournament.get(tournament.id)
        if current is None or _entry_priority(row) > _entry_priority(current):
            best_by_tournament[tournament.id] = row
    entries = [row for row in entries if best_by_tournament.get(row[1].id) is row]

    trophies: list[_TrophyRow] = []
    tournament_history: list[dict] = []
    categories: dict[str, list[dict]] = defaultdict(list)

    from backend.wbl import stage_display_name, tournament_display_name, uses_family_logo

    seen_tournaments: set[int] = set()
    for entry, tournament, stage in entries:
        if tournament.id not in seen_tournaments:
            seen_tournaments.add(tournament.id)
            category = _tournament_category(tournament)
            placement = _placement_label(db, team_id=team_id, tournament=tournament, entry=entry, stage=stage)
            rank = placement_rank(placement)
            branded_name = tournament_display_name(tournament)
            branded_stage = (
                stage_display_name(stage.name, wbl=True)
                if uses_family_logo(tournament)
                else stage.name
            )
            row = {
                "season": tournament.season,
                "tournament_id": tournament.id,
                "tournament_name": branded_name,
                "abbreviation": tournament.abbreviation,
                "type": tournament.type,
                "phase": tournament.phase,
                "category": category,
                "placement": placement,
                "rank": rank,
                "status": entry.status,
                "stage_name": branded_stage,
                "stage_number": stage.stage_number,
            }
            tournament_history.append(row)
            categories[category].append(row)

            if entry.status == "champion":
                final_stage = final_stage_for_tournament(db, tournament.id)
                if final_stage is not None and entry.stage_id == final_stage.id:
                    trophies.append(
                        _TrophyRow(
                            season=tournament.season,
                            tournament_id=tournament.id,
                            tournament_name=branded_name,
                            abbreviation=tournament.abbreviation,
                            category=category,
                            label=branded_name,
                            type=tournament.type,
                            phase=tournament.phase,
                        )
                    )

    league_titles = [row for row in history if row.final_standing == 1]
    league_history = [
        {
            "season": row.season,
            "wins": row.wins,
            "losses": row.losses,
            "win_pct": _win_pct(row.wins, row.losses),
            "final_standing": row.final_standing,
            "movement": row.movement,
            "league_id": row.league_id,
            "placement": "Champion" if row.final_standing == 1 else f"#{row.final_standing}" if row.final_standing else "—",
            "rank": row.final_standing,
            "almanac_path": (
                f"/almanac/league/{row.league_id}/{row.season}" if row.league_id is not None else None
            ),
        }
        for row in history
    ]

    league_best = _best_finish(
        [{"season": row.season, "placement": f"#{row.final_standing}", "rank": row.final_standing} for row in history if row.final_standing]
    )

    def _cat_trophies(category: str) -> list[dict]:
        return [
            {"season": t.season, "name": t.tournament_name, "abbreviation": t.abbreviation, "label": t.label}
            for t in trophies
            if t.category == category
        ]

    def _cat_count(category: str) -> int:
        return len(_cat_trophies(category))

    def _cat_best(category: str) -> dict | None:
        return _best_finish(categories.get(category, []))

    preseason = _title_or_best(
        count=_cat_count("preseason"),
        trophies=_cat_trophies("preseason"),
        best=_cat_best("preseason"),
        label="Preseason titles",
    )
    league_playoffs = _title_or_best(
        count=_cat_count("league_playoffs"),
        trophies=_cat_trophies("league_playoffs"),
        best=_cat_best("league_playoffs"),
        label="Playoff titles",
    )
    gac = _title_or_best(
        count=_cat_count("gac"),
        trophies=_cat_trophies("gac"),
        best=_cat_best("gac"),
        label="GAC titles",
    )
    table_title_rows = [
        {"season": row.season, "name": "League champion", "label": f"League champion '{str(row.season)[-2:]}'"}
        for row in league_titles
    ]
    if (
        not national
        and not any(row.season == season for row in history)
        and _won_current_season_table(db, team, season)
    ):
        table_title_rows.append(
            {"season": season, "name": "League champion", "label": f"League champion '{str(season)[-2:]}'"}
        )
    table_titles = _title_or_best(
        count=len(table_title_rows),
        trophies=sorted(table_title_rows, key=lambda row: -row["season"]),
        best=league_best,
        label="League titles",
    )

    regional = _title_or_best(
        count=_cat_count("regional"),
        trophies=_cat_trophies("regional"),
        best=_cat_best("regional"),
        label="Regional cups",
    )
    world_cup = _title_or_best(
        count=_cat_count("world_cup"),
        trophies=_cat_trophies("world_cup"),
        best=_cat_best("world_cup"),
        label="World Cup titles",
    )
    wbc = _title_or_best(
        count=_cat_count("wbc"),
        trophies=_cat_trophies("wbc"),
        best=_cat_best("wbc"),
        label="WBC titles",
    )

    intl_combined_count = _cat_count("regional") + _cat_count("world_cup") + _cat_count("wbc")
    intl_combined_trophies = _cat_trophies("regional") + _cat_trophies("world_cup") + _cat_trophies("wbc")
    intl_best = _best_finish(categories.get("regional", []) + categories.get("world_cup", []) + categories.get("wbc", []))
    intl_combined = _title_or_best(
        count=intl_combined_count,
        trophies=intl_combined_trophies,
        best=intl_best,
        label="International titles",
    )

    trophy_case = sorted(
        [
            {
                "season": t.season,
                "tournament_id": t.tournament_id,
                "name": t.tournament_name,
                "abbreviation": t.abbreviation,
                "category": t.category,
                "label": t.label,
                "type": t.type,
                "image_path": _trophy_image_path(
                    category=t.category,
                    phase=t.phase,
                    tournament_name=t.tournament_name,
                    abbreviation=t.abbreviation,
                ),
            }
            for t in trophies
        ]
        + [
            {
                "season": row["season"],
                "tournament_id": None,
                "name": "Table Champion",
                "abbreviation": None,
                "category": "table_champion",
                "label": row["label"],
                "type": "league",
                "image_path": _trophy_image_path(category="table_champion"),
            }
            for row in table_title_rows
        ],
        key=lambda item: (-item["season"], item["name"]),
    )
    # Total trophies must match the visible trophy case. Summing selected
    # category buckets alone drops cup/other titles (e.g. American Cup is
    # type=league_cup, phase="" -> category "other"), which is how a club
    # could show two trophies in the case but only one total (SIM-482).
    total_club_trophies = len(trophy_case)

    intl_lookup = build_intl_record_lookup(db, season=season, team_ids={team_id}) if national else {}
    intl_wins, intl_losses = intl_lookup.get(team_id, (0, 0))

    club_current_event = _club_current_event_record(db, team_id=team_id, season=season) if not national else None
    club_current_year = _club_game_record(db, team_id=team_id, season=season) if not national else None
    club_all_time = _club_game_record(db, team_id=team_id) if not national else None
    club_nonleague = _club_game_record(db, team_id=team_id, scope="nonleague") if not national else None

    cup_trophies = [
        trophy for trophy in trophies
        if trophy.category not in {"league_playoffs", "gac", "table_champion"}
    ]
    cup_results = [
        row for row in tournament_history
        if row.get("category") not in {"league_playoffs", "gac"}
    ]
    cup_results.sort(key=lambda row: (-int(row.get("season") or 0), int(row.get("tournament_id") or 0)))
    gac_results = [row for row in tournament_history if row.get("category") == "gac"]
    gac_seasons = sorted({int(row["season"]) for row in gac_results if row.get("season") is not None}, reverse=True)
    gac_streak = 0
    expected = season
    for gac_season in gac_seasons:
        if gac_season == expected:
            gac_streak += 1
            expected -= 1
        else:
            break
    gac_display = f"{gac_streak} seasons" if gac_streak > 1 else (str(gac_seasons[0]) if gac_seasons else "—")
    playoff_appearances = len({
        (int(row.get("season") or 0), int(row.get("tournament_id") or 0))
        for row in tournament_history
        if row.get("category") == "league_playoffs"
    })
    division_titles = _division_title_count(db, team_id=team_id)

    from backend.club_power_ratings import historical_power_rank_extrema, rating_lookup

    power = rating_lookup(db).get(team_id) if not national else None
    power_rank = int(power["power_rank"]) if power and power.get("power_rank") is not None else None
    power_rating = float(power["power_rating"]) if power and power.get("power_rating") is not None else None
    power_extrema = historical_power_rank_extrema(db, team_id) if not national else {"best": None, "worst": None}

    header = {
        **team_payload(team, league),
        **structure,
        "league": league_payload(league) if league else None,
        "league_region": league.region if league else None,
        "nation_region": nation.region if nation else None,
        "region": (nation.region if nation else (league.region if league else None)),
        "country_team_id": country_team_id,
        "nation_id": nation.id if nation else None,
    }

    last_championship = None
    if trophy_case:
        latest = trophy_case[0]
        yy = str(latest["season"])[-2:]
        last_championship = {
            "season": latest["season"],
            "name": latest["name"],
            "category": latest["category"],
            "tournament_id": latest.get("tournament_id"),
            "display": f"{latest['name']} '{yy}",
            "label": latest.get("label") or latest["name"],
        }

    last_title_box = (
        {
            "count": 1,
            "display": last_championship["display"],
            "season": last_championship["season"],
            "name": last_championship["name"],
            "label": "Last championship",
        }
        if last_championship
        else {"count": 0, "display": "—", "label": "Last championship"}
    )

    if national:
        intl_career_wins, intl_career_losses, intl_career_seasons = build_intl_career_record(db, team_id)
        stat_boxes = {
            "current_record": {"wins": intl_wins, "losses": intl_losses, "win_pct": _win_pct(intl_wins, intl_losses)},
            "career_record": {
                "wins": intl_career_wins,
                "losses": intl_career_losses,
                "win_pct": _win_pct(intl_career_wins, intl_career_losses),
                "seasons": intl_career_seasons,
            },
            "last_championship": last_title_box,
            "tournaments_entered": len(seen_tournaments),
            "regional_cups": regional,
            "world_cup_titles": world_cup,
            "wbc_titles": wbc,
            "international_titles": intl_combined,
            "total_trophies": {"count": len(trophy_case), "display": str(len(trophy_case))},
        }
    else:
        stat_boxes = {
            "current_record": {"wins": wins, "losses": losses, "win_pct": _win_pct(wins, losses)},
            "career_record": {
                "wins": career_wins,
                "losses": career_losses,
                "win_pct": _win_pct(career_wins, career_losses),
                "seasons": len(history) + (1 if wins or losses else 0),
            },
            "current_event_record": club_current_event,
            "current_year_record": club_current_year,
            "all_time_record": club_all_time,
            "nonleague_record": club_nonleague,
            "last_championship": last_title_box,
            "preseason_titles": preseason,
            "cup_championships": {
                "count": len(cup_trophies),
                "display": str(len(cup_trophies)),
                "trophies": [
                    {"season": trophy.season, "name": trophy.tournament_name}
                    for trophy in sorted(cup_trophies, key=lambda row: -row.season)
                ],
            },
            "last_cup_title": (
                {
                    "season": cup_trophies[0].season,
                    "name": cup_trophies[0].tournament_name,
                    "display": f"{cup_trophies[0].tournament_name} '{str(cup_trophies[0].season)[-2:]}",
                }
                if cup_trophies
                else {"count": 0, "display": "—"}
            ),
            "last_cup_results": [
                {
                    "season": row["season"],
                    "name": row["tournament_name"],
                    "placement": row["placement"],
                }
                for row in cup_results[:2]
            ],
            "playoff_appearances": {"count": playoff_appearances, "display": str(playoff_appearances)},
            "division_titles": {"count": division_titles, "display": str(division_titles)},
            "league_titles": table_titles,
            "playoff_titles": league_playoffs,
            "gac_titles": gac,
            "gac_appearance": {"display": gac_display, "seasons": gac_seasons},
            "gac_appearances": {"count": len(gac_seasons), "display": str(len(gac_seasons))},
            "total_trophies": {"count": total_club_trophies, "display": str(total_club_trophies)},
            "power": {
                "count": round(power_rating or 1500.0, 1),
                "display": str(round(power_rating or 1500.0, 1)),
            },
            "power_rank": {
                "count": power_rank,
                "display": f"#{power_rank}" if power_rank is not None else "—",
            },
            "power_best_rank": {
                "count": power_extrema["best"]["rank"] if power_extrema["best"] else None,
                "display": (
                    f"#{power_extrema['best']['rank']} | {power_extrema['best']['rating']}"
                    if power_extrema["best"]
                    else "—"
                ),
            },
            "power_worst_rank": {
                "count": power_extrema["worst"]["rank"] if power_extrema["worst"] else None,
                "display": (
                    f"#{power_extrema['worst']['rank']} | {power_extrema['worst']['rating']}"
                    if power_extrema["worst"]
                    else "—"
                ),
            },
        }

    awards = [] if national else list_team_awards(db, team_id=team_id)
    hall_of_fame = [] if national else list_hof_for_team(db, team_id)
    retired_numbers = retired_numbers_block(db, team)
    rivals = rivals_block(db, team)
    big_xii = _big_xii_levels(db, team_id, season=season)

    payload = {
        "team_id": team_id,
        "is_national": national,
        "header": header,
        "stat_boxes": stat_boxes,
        "trophy_case": trophy_case,
        "league_history": league_history,
        "tournament_history": tournament_history,
        "franchise_events": [] if national else events_for_team(db, team_id),
        "awards": awards,
        "hall_of_fame": hall_of_fame,
        "retired_numbers": retired_numbers,
        "rivals": rivals,
        "last_championship": last_championship,
        "big_xii": big_xii,
    }
    db.info.setdefault("team_profiles", {})[team_id] = payload
    return payload


def _stats_played(row) -> bool:
    """True when the player actually appeared, not a 0–0 placeholder row."""
    games = int(getattr(row, "games", 0) or 0)
    pa = int(getattr(row, "pa", 0) or 0)
    gs = int(getattr(row, "gs", 0) or 0)
    try:
        ip = float(getattr(row, "ip", 0) or 0)
    except (TypeError, ValueError):
        ip = 0.0
    return games > 0 or pa > 0 or gs > 0 or ip > 0


def player_trophy_case(db: Session, player_id: int) -> list[dict]:
    """Championships this player had playing time on. Same trophy art as the team case."""
    from backend.models import PlayerSeasonStats, PlayerTournamentStats

    season_rows = list(db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.player_id == player_id)).all())
    tournament_rows = list(
        db.scalars(select(PlayerTournamentStats).where(PlayerTournamentStats.player_id == player_id)).all()
    )
    played_seasons = [row for row in season_rows if _stats_played(row) and row.team_id]
    played_events = [row for row in tournament_rows if _stats_played(row) and row.team_id]
    team_ids = {row.team_id for row in played_seasons} | {row.team_id for row in played_events}
    teams = (
        {row.id: row for row in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()} if team_ids else {}
    )

    case: list[dict] = []
    seasons = {row.season for row in played_seasons}
    history = (
        list(
            db.scalars(
                select(TeamSeasonHistory).where(
                    TeamSeasonHistory.team_id.in_(team_ids),
                    TeamSeasonHistory.season.in_(seasons),
                    TeamSeasonHistory.final_standing == 1,
                )
            ).all()
        )
        if team_ids and seasons
        else []
    )
    champion_keys = {(row.team_id, row.season) for row in history}
    state = db.get(CurrentSeasonState, 1)
    current_season = state.season if state else None
    if current_season is not None:
        current_teams = {row.team_id for row in played_seasons if row.season == current_season}
        for team_id in current_teams:
            team = teams.get(team_id)
            if team is not None and _won_current_season_table(db, team, current_season):
                champion_keys.add((team_id, current_season))
    seen_table: set[tuple[int, int]] = set()
    for row in played_seasons:
        key = (row.team_id, row.season)
        if key not in champion_keys or key in seen_table:
            continue
        seen_table.add(key)
        team = teams.get(row.team_id)
        case.append(
            {
                "season": row.season,
                "tournament_id": None,
                "name": "Table Champion",
                "abbreviation": None,
                "category": "table_champion",
                "label": f"Table Champion '{str(row.season)[-2:]}'",
                "type": "league",
                "image_path": _trophy_image_path(category="table_champion"),
                "team_id": row.team_id,
                "team_name": team.name if team else None,
                "team_abbreviation": team.abbreviation if team else None,
            }
        )

    tournament_ids = {row.tournament_id for row in played_events}
    tournaments = (
        {row.id: row for row in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()}
        if tournament_ids
        else {}
    )
    entry_rows = (
        list(
            db.execute(
                select(TournamentEntry, TournamentStage)
                .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
                .where(
                    TournamentEntry.tournament_id.in_(tournament_ids),
                    TournamentEntry.team_id.in_(team_ids),
                    TournamentEntry.status == "champion",
                )
            ).all()
        )
        if tournament_ids and team_ids
        else []
    )
    best: dict[tuple[int, int], tuple] = {}
    for entry, stage in entry_rows:
        key = (entry.tournament_id, entry.team_id)
        current = best.get(key)
        if current is None or (stage.stage_number or 0) > (current[1].stage_number or 0):
            best[key] = (entry, stage)

    seen_events: set[tuple[int, int]] = set()
    for row in played_events:
        key = (row.tournament_id, row.team_id)
        if key in seen_events:
            continue
        pair = best.get(key)
        if pair is None:
            continue
        entry, _stage = pair
        tournament = tournaments.get(row.tournament_id)
        if tournament is None:
            continue
        final_stage = final_stage_for_tournament(db, tournament.id)
        if final_stage is None or entry.stage_id != final_stage.id:
            continue
        seen_events.add(key)
        team = teams.get(row.team_id)
        category = _tournament_category(tournament)
        from backend.wbl import tournament_display_name

        branded_name = tournament_display_name(tournament)
        case.append(
            {
                "season": tournament.season,
                "tournament_id": tournament.id,
                "name": branded_name,
                "abbreviation": tournament.abbreviation,
                "category": category,
                "label": branded_name,
                "type": tournament.type,
                "image_path": _trophy_image_path(
                    category=category,
                    phase=tournament.phase,
                    tournament_name=branded_name,
                    abbreviation=tournament.abbreviation,
                ),
                "team_id": row.team_id,
                "team_name": team.name if team else None,
                "team_abbreviation": team.abbreviation if team else None,
            }
        )

    return sorted(case, key=lambda item: (-item["season"], item["name"]))
