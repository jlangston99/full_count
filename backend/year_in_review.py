"""
FILE GUIDE — year-in-review snapshots (SIM-237)
===============================================
Builds one template-driven world review per completed season from almanac,
awards, milestones, and (when present) record-break events. Persists a
YearInReview JSON row for fast browse; GET can backfill if missing.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.awards import AWARD_FORMULA_VERSION, list_season_awards
from backend.milestones import list_season_milestones
from backend.models import (
    LeagueSeasonAlmanac,
    Tournament,
    TournamentAlmanac,
    YearInReview,
)

_HEADLINE_TMPL = "Year in Review: {season}"
_LEDE_TMPL = (
    "A fact sheet for {season}: {league_n} league champion{league_s}, "
    "{cup_n} tournament champion{cup_s}, {award_n} award{award_s}, "
    "and {milestone_n} milestone{milestone_s}."
)
_CHAMPIONS_LEDE_TMPL = (
    "{league_n} league title{league_s} and {cup_n} cup crown{cup_s} "
    "highlight the {season} championships."
)
_AWARDS_LEDE_TMPL = "{count} published honor{s} across leagues and tournaments in {season}."
_MILESTONES_LEDE_TMPL = "{count} rare achievement{s} entered the book in {season}."
_RECORDS_LEDE_TMPL = "{count} record book break{s} in {season}."
_RECORDS_EMPTY = (
    "Record breaks will appear here once the record books feature publishes events for this season."
)
_STANDOUTS_LEDE_TMPL = "Standout names from {season} award rolls and statistical leaders."


def _plural(n: int) -> str:
    return "" if n == 1 else "s"


def _mark_review_persist(db: Session) -> None:
    db.info["pending_year_in_review_backfill"] = True


def _team_label(team: dict | None) -> str | None:
    if not isinstance(team, dict):
        return None
    name = f"{team.get('name') or ''} {team.get('nick_name') or ''}".strip()
    return name or team.get("abbreviation") or None


def _champion_from_league_almanac(payload: dict) -> dict | None:
    champion = payload.get("champion")
    if not isinstance(champion, dict):
        return None
    return {
        "kind": "league",
        "league_id": payload.get("league_id"),
        "league_name": payload.get("league_name"),
        "league_abbreviation": payload.get("league_abbreviation"),
        "team_id": champion.get("id"),
        "team_abbreviation": champion.get("abbreviation"),
        "team_name": _team_label(champion),
        "wins": champion.get("wins"),
        "losses": champion.get("losses"),
        "source": {
            "type": "league_almanac",
            "league_id": payload.get("league_id"),
            "season": payload.get("season"),
        },
    }


def _champion_from_tournament_almanac(payload: dict) -> dict | None:
    champion = payload.get("champion")
    if not isinstance(champion, dict):
        return None
    return {
        "kind": "tournament",
        "tournament_id": payload.get("tournament_id"),
        "tournament_name": payload.get("name"),
        "tournament_abbreviation": payload.get("abbreviation"),
        "tournament_type": payload.get("type"),
        "team_id": champion.get("id"),
        "team_abbreviation": champion.get("abbreviation"),
        "team_name": _team_label(champion),
        "source": {
            "type": "tournament_almanac",
            "tournament_id": payload.get("tournament_id"),
            "season": payload.get("season"),
        },
    }


def _award_ref(award: dict) -> dict:
    return {
        "award_id": award.get("id"),
        "award_type": award.get("award_type"),
        "award_label": award.get("award_label") or award.get("award_type"),
        "position": award.get("position"),
        "player_id": award.get("player_id"),
        "player_name": award.get("player_name"),
        "team_id": award.get("team_id"),
        "team": award.get("team"),
        "league_id": award.get("league_id"),
        "tournament_id": award.get("tournament_id"),
        "source": {
            "type": "season_award",
            "award_id": award.get("id"),
            "player_id": award.get("player_id"),
        },
    }


def _milestone_ref(row: dict) -> dict:
    return {
        "milestone_id": row.get("id"),
        "milestone_type": row.get("milestone_type"),
        "milestone_label": row.get("milestone_label") or row.get("milestone_type"),
        "player_id": row.get("player_id"),
        "player_name": row.get("player_name"),
        "team_id": row.get("team_id"),
        "team": row.get("team"),
        "league_id": row.get("league_id"),
        "game_id": row.get("game_id"),
        "source": {
            "type": "player_milestone",
            "milestone_id": row.get("id"),
            "player_id": row.get("player_id"),
        },
    }


def _record_breaks_for_season(db: Session, season: int) -> list[dict[str, Any]]:
    """Soft-depend on SIM-236 record break events when available."""
    try:
        from backend.models import Player, RecordBreakEvent
    except Exception:
        return []
    rows = list(
        db.scalars(
            select(RecordBreakEvent)
            .where(RecordBreakEvent.season == season)
            .order_by(RecordBreakEvent.id)
        ).all()
    )
    if not rows:
        return []
    player_ids = {row.player_id for row in rows}
    players = {
        row.id: row for row in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    }
    items: list[dict[str, Any]] = []
    for row in rows:
        player = players.get(row.player_id)
        items.append(
            {
                "event_id": row.id,
                "record_key": row.record_key,
                "scope": row.scope,
                "book_key": row.book_key,
                "player_id": row.player_id,
                "player_name": player.name if player else None,
                "team_id": row.team_id,
                "new_value": row.new_value,
                "headline": row.headline,
                "source": {
                    "type": "record_break_event",
                    "event_id": row.id,
                    "player_id": row.player_id,
                },
            }
        )
    return items


def _standouts_from_awards(awards: list[dict]) -> list[dict]:
    priority = {"mvp": 0, "cy_young": 1, "roty": 2, "rookie_of_the_year": 2}
    scored: list[tuple[int, dict]] = []
    for award in awards:
        award_type = str(award.get("award_type") or "").lower()
        rank = priority.get(award_type, 50)
        if award.get("player_id"):
            scored.append((rank, award))
    scored.sort(key=lambda item: (item[0], item[1].get("id") or 0))
    seen: set[int] = set()
    out: list[dict] = []
    for _, award in scored:
        pid = int(award["player_id"])
        if pid in seen:
            continue
        seen.add(pid)
        out.append(
            {
                "player_id": pid,
                "player_name": award.get("player_name"),
                "reason": award.get("award_label") or award.get("award_type"),
                "award_type": award.get("award_type"),
                "source": {
                    "type": "season_award",
                    "award_id": award.get("id"),
                    "player_id": pid,
                },
            }
        )
        if len(out) >= 8:
            break
    return out


def build_year_in_review_payload(db: Session, season: int) -> dict[str, Any] | None:
    """Compose review JSON from almanacs + awards + milestones (+ records)."""
    league_rows = list(
        db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season == season)).all()
    )
    tournament_pairs = list(
        db.execute(
            select(TournamentAlmanac, Tournament)
            .join(Tournament, Tournament.id == TournamentAlmanac.tournament_id)
            .where(Tournament.season == season)
        ).all()
    )

    league_champions: list[dict] = []
    source_refs: list[dict] = []
    for row in league_rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        champion = _champion_from_league_almanac(payload)
        if champion:
            league_champions.append(champion)
            source_refs.append(champion["source"])

    tournament_champions: list[dict] = []
    for almanac_row, tournament in tournament_pairs:
        payload = almanac_row.payload if isinstance(almanac_row.payload, dict) else {}
        if not payload.get("name"):
            payload = {
                **payload,
                "name": tournament.name,
                "abbreviation": tournament.abbreviation,
                "type": tournament.type,
            }
        if not payload.get("tournament_id"):
            payload = {
                **payload,
                "tournament_id": tournament.id,
                "season": tournament.season,
            }
        champion = _champion_from_tournament_almanac(payload)
        if champion:
            tournament_champions.append(champion)
            source_refs.append(champion["source"])

    awards = list_season_awards(db, season=season)
    award_items = [_award_ref(item) for item in awards]
    for item in award_items:
        source_refs.append(item["source"])

    milestones = list_season_milestones(db, season=season)
    milestone_items = [_milestone_ref(item) for item in milestones]
    for item in milestone_items:
        source_refs.append(item["source"])

    record_items = _record_breaks_for_season(db, season)
    for item in record_items:
        source_refs.append(item["source"])

    if not (
        league_champions
        or tournament_champions
        or award_items
        or milestone_items
        or record_items
        or league_rows
        or tournament_pairs
    ):
        return None

    league_n = len(league_champions)
    cup_n = len(tournament_champions)
    award_n = len(award_items)
    milestone_n = len(milestone_items)
    record_n = len(record_items)
    standouts = _standouts_from_awards(awards)

    return {
        "kind": "year_in_review",
        "season": season,
        "headline": _HEADLINE_TMPL.format(season=season),
        "lede": _LEDE_TMPL.format(
            season=season,
            league_n=league_n,
            league_s=_plural(league_n),
            cup_n=cup_n,
            cup_s=_plural(cup_n),
            award_n=award_n,
            award_s=_plural(award_n),
            milestone_n=milestone_n,
            milestone_s=_plural(milestone_n),
        ),
        "sections": {
            "champions": {
                "title": "Champions",
                "lede": _CHAMPIONS_LEDE_TMPL.format(
                    season=season,
                    league_n=league_n,
                    league_s=_plural(league_n),
                    cup_n=cup_n,
                    cup_s=_plural(cup_n),
                ),
                "league_champions": league_champions,
                "tournament_champions": tournament_champions,
            },
            "awards": {
                "title": "Awards",
                "lede": _AWARDS_LEDE_TMPL.format(season=season, count=award_n, s=_plural(award_n)),
                "items": award_items,
            },
            "milestones": {
                "title": "Milestones",
                "lede": _MILESTONES_LEDE_TMPL.format(
                    season=season, count=milestone_n, s=_plural(milestone_n)
                ),
                "items": milestone_items,
            },
            "records": {
                "title": "Records",
                "lede": (
                    _RECORDS_LEDE_TMPL.format(season=season, count=record_n, s=_plural(record_n))
                    if record_n
                    else _RECORDS_EMPTY
                ),
                "items": record_items,
            },
            "standouts": {
                "title": "Standout players",
                "lede": _STANDOUTS_LEDE_TMPL.format(season=season),
                "items": standouts,
            },
        },
        "source_refs": source_refs,
        "counts": {
            "league_champions": league_n,
            "tournament_champions": cup_n,
            "awards": award_n,
            "milestones": milestone_n,
            "records": record_n,
            "standouts": len(standouts),
        },
        "awards_formula_version": AWARD_FORMULA_VERSION,
    }


def write_year_in_review(db: Session, season: int) -> YearInReview | None:
    """Upsert the YearInReview row for a season."""
    payload = build_year_in_review_payload(db, season)
    if payload is None:
        return None
    row = db.scalar(select(YearInReview).where(YearInReview.season == season))
    if row is None:
        row = YearInReview(season=season, payload=payload)
        db.add(row)
    else:
        row.payload = payload
    db.flush()
    return row


def get_year_in_review(db: Session, season: int, *, backfill: bool = True) -> dict[str, Any] | None:
    """Return stored review payload; optionally build and persist when missing."""
    row = db.scalar(select(YearInReview).where(YearInReview.season == season))
    if row is not None and isinstance(row.payload, dict) and row.payload.get("kind") == "year_in_review":
        if row.payload.get("awards_formula_version") == AWARD_FORMULA_VERSION or not backfill:
            return row.payload
    if not backfill:
        return None
    written = write_year_in_review(db, season)
    if written is not None:
        _mark_review_persist(db)
        return written.payload
    return None


def list_year_in_review_seasons(db: Session) -> list[int]:
    """Seasons that already have a stored year-in-review row (newest first)."""
    return list(db.scalars(select(YearInReview.season).order_by(YearInReview.season.desc())).all())


def assert_review_awards_match_almanac(db: Session, season: int) -> None:
    """Every award player_id in the review must appear on an almanac awards list."""
    review = get_year_in_review(db, season, backfill=False)
    if review is None:
        raise AssertionError(f"No year-in-review for season {season}")
    review_ids = {
        int(item["player_id"])
        for item in (review.get("sections") or {}).get("awards", {}).get("items") or []
        if item.get("player_id") is not None
    }
    almanac_ids: set[int] = set()
    for row in db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season == season)).all():
        payload = row.payload if isinstance(row.payload, dict) else {}
        for award in payload.get("awards") or []:
            if award.get("player_id") is not None:
                almanac_ids.add(int(award["player_id"]))
    tournament_ids = list(db.scalars(select(Tournament.id).where(Tournament.season == season)).all())
    if tournament_ids:
        for row in db.scalars(
            select(TournamentAlmanac).where(TournamentAlmanac.tournament_id.in_(tournament_ids))
        ).all():
            payload = row.payload if isinstance(row.payload, dict) else {}
            for award in payload.get("awards") or []:
                if award.get("player_id") is not None:
                    almanac_ids.add(int(award["player_id"]))
    missing = review_ids - almanac_ids
    if missing:
        raise AssertionError(
            f"Year-in-review award player_ids not found in almanac awards for {season}: {sorted(missing)}"
        )
