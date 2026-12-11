"""
FILE GUIDE — frozen yearbook snapshots (SIM-295)
================================================
At the season boundary, persist one JSON yearbook: league champions, awards,
World Cup result, baseball-quality deltas, and top OPS (plus WAR when that
column exists). Narrative blurbs are written onto the same payload.

GET serves the stored JSON. It does not rebuild a year that already has a
snapshot, so later roster or stat edits cannot change year N.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.awards import list_season_awards
from backend.models import (
    LeagueSeasonAlmanac,
    Player,
    PlayerSeasonStats,
    Team,
    Tournament,
    YearbookSnapshot,
)
from backend.tournament_champions import tournament_champion_team

_WORLD_CUP_NAMES = frozenset({"World Cup", "World National Cup"})
_OPS_LEADER_LIMIT = 5
_WAR_LEADER_LIMIT = 5
_BQ_DELTA_LIMIT = 10
_MIN_BATTING_PA = 1


def _mark_yearbook_persist(db: Session) -> None:
    db.info["pending_yearbook_backfill"] = True


def _plural(n: int) -> str:
    return "" if n == 1 else "s"


def _team_label(team: dict | None) -> str | None:
    if not isinstance(team, dict):
        return None
    name = f"{team.get('name') or ''} {team.get('nick_name') or ''}".strip()
    return name or team.get("abbreviation") or None


def _stored_payload(payload: object) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("kind") != "yearbook":
        return None
    if not isinstance(payload.get("blurbs"), dict) or not payload["blurbs"]:
        return None
    return payload


def _league_champion(payload: dict) -> dict | None:
    champion = payload.get("champion")
    if not isinstance(champion, dict) or not champion.get("id"):
        return None
    team_id = int(champion["id"])
    league_id = payload.get("league_id")
    season = payload.get("season")
    return {
        "league_id": league_id,
        "league_name": payload.get("league_name"),
        "league_abbreviation": payload.get("league_abbreviation"),
        "team_id": team_id,
        "team_name": _team_label(champion),
        "team_abbreviation": champion.get("abbreviation"),
        "wins": champion.get("wins"),
        "losses": champion.get("losses"),
        "team_path": f"/teams/{team_id}",
        "league_path": f"/leagues/{league_id}" if league_id else None,
        "almanac_path": (
            f"/almanac/league/{league_id}/{season}" if league_id is not None and season is not None else None
        ),
    }


def _award_snapshot(item: dict) -> dict:
    team = item.get("team") if isinstance(item.get("team"), dict) else None
    player_id = item.get("player_id")
    team_id = item.get("team_id") or (team or {}).get("id")
    formula = item.get("formula_snapshot") if isinstance(item.get("formula_snapshot"), dict) else {}
    league_id = item.get("league_id")
    tournament_id = item.get("tournament_id")
    season = item.get("season")
    return {
        "id": item.get("id"),
        "award_type": item.get("award_type"),
        "award_label": item.get("award_label") or item.get("award_type"),
        "position": item.get("position"),
        "player_id": player_id,
        "player_name": item.get("player_name"),
        "player_path": f"/players/{player_id}" if player_id else None,
        "team_id": team_id,
        "team_name": _team_label(team),
        "team_abbreviation": (team or {}).get("abbreviation"),
        "team_path": f"/teams/{team_id}" if team_id else None,
        "league_id": league_id,
        "tournament_id": tournament_id,
        "score": formula.get("score"),
        "almanac_path": (
            f"/almanac/league/{league_id}/{season}"
            if league_id is not None and season is not None
            else (f"/almanac/tournament/{tournament_id}" if tournament_id else None)
        ),
    }


def _world_cup_snapshot(db: Session, season: int) -> dict | None:
    tournament = db.scalar(
        select(Tournament)
        .where(and_(Tournament.season == season, Tournament.name.in_(tuple(_WORLD_CUP_NAMES))))
        .order_by(Tournament.id.desc())
    )
    if tournament is None:
        return None
    team = tournament_champion_team(db, tournament.id) if tournament.status == "complete" else None
    champion = None
    if team is not None:
        champion = {
            "team_id": team.id,
            "team_name": f"{team.name} {team.nick_name}".strip(),
            "team_abbreviation": team.abbreviation,
            "team_path": f"/teams/{team.id}",
        }
    return {
        "played": tournament.status == "complete",
        "status": tournament.status,
        "tournament_id": tournament.id,
        "name": tournament.name,
        "season": tournament.season,
        "champion": champion,
        "tournament_path": f"/tournaments/{tournament.id}",
        "almanac_path": f"/almanac/tournament/{tournament.id}",
    }


def _bq_deltas_from_summary(summary: dict | None) -> list[dict]:
    if not isinstance(summary, dict):
        return []
    rows: list[dict] = []
    for row in summary.get("changed") or []:
        if not isinstance(row, dict):
            continue
        try:
            start = float(row.get("from_stored", row.get("from") or 0) or 0)
            end = float(row.get("to_stored", row.get("to") or 0) or 0)
        except (TypeError, ValueError):
            continue
        if abs(end - start) < 1e-9:
            continue
        nation_id = row.get("nation_id")
        rows.append(
            {
                "nation_id": nation_id,
                "name": row.get("name"),
                "from_label": row.get("from_label") or str(row.get("from")),
                "to_label": row.get("to_label") or str(row.get("to")),
                "from_stored": start,
                "to_stored": end,
                "delta": round(end - start, 4),
                "nation_path": f"/nations/{nation_id}" if nation_id else None,
            }
        )
    rows.sort(key=lambda item: abs(float(item["delta"])), reverse=True)
    return rows[:_BQ_DELTA_LIMIT]


def _leader_rows(
    db: Session,
    season: int,
    *,
    column: str,
    limit: int,
) -> list[dict]:
    stat_column = getattr(PlayerSeasonStats, column, None)
    if stat_column is None or column not in PlayerSeasonStats.__table__.columns:
        return []
    pairs = db.execute(
        select(PlayerSeasonStats, Player)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(
            and_(
                PlayerSeasonStats.season == season,
                PlayerSeasonStats.pa >= _MIN_BATTING_PA,
                stat_column.is_not(None),
            )
        )
        .order_by(stat_column.desc(), PlayerSeasonStats.player_id.asc())
        .limit(limit)
    ).all()
    team_ids = {stats.team_id for stats, _player in pairs if stats.team_id}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    leaders: list[dict] = []
    for stats, player in pairs:
        team = teams.get(stats.team_id) if stats.team_id else None
        value = getattr(stats, column, None)
        leaders.append(
            {
                "player_id": player.id,
                "player_name": player.name,
                "player_path": f"/players/{player.id}",
                "team_id": stats.team_id,
                "team_name": f"{team.name} {team.nick_name}".strip() if team else None,
                "team_abbreviation": team.abbreviation if team else None,
                "team_path": f"/teams/{stats.team_id}" if stats.team_id else None,
                column: value,
                "ops": stats.ops,
                "ops_plus": stats.ops_plus,
                "pa": stats.pa,
            }
        )
    return leaders


def _blurbs(
    *,
    season: int,
    league_champions: list[dict],
    awards: list[dict],
    world_cup: dict | None,
    bq_deltas: list[dict],
    top_ops: list[dict],
    top_war: list[dict] | None,
) -> dict[str, str]:
    league_n = len(league_champions)
    if league_n == 0:
        champions = f"No league champion was archived for {season}."
    elif league_n == 1:
        champ = league_champions[0]
        champions = (
            f"{champ.get('team_name') or 'The champion'} won the "
            f"{champ.get('league_name') or 'league'} title in {season}."
        )
    else:
        names = ", ".join(
            f"{item.get('team_name') or 'Champion'} ({item.get('league_name') or 'league'})"
            for item in league_champions[:4]
        )
        extra = f" and {league_n - 4} more" if league_n > 4 else ""
        champions = f"{league_n} league titles were decided in {season}: {names}{extra}."

    award_n = len(awards)
    if award_n == 0:
        awards_text = f"No awards were published for {season}."
    else:
        lead = awards[0]
        awards_text = (
            f"{award_n} honor{'' if award_n == 1 else 's'} were published in {season}, "
            f"including {lead.get('award_label') or 'an award'} for {lead.get('player_name') or 'a player'}."
        )

    if world_cup is None:
        cup_text = f"The World Cup was not played in {season}."
    elif world_cup.get("champion"):
        winner = world_cup["champion"]
        cup_name = world_cup.get("name") or "World Cup"
        cup_text = f"{winner.get('team_name') or 'The champion'} won the {season} {cup_name}."
    elif world_cup.get("played"):
        cup_text = f"The {season} {world_cup.get('name') or 'World Cup'} finished without a recorded champion."
    else:
        cup_text = f"The {season} {world_cup.get('name') or 'World Cup'} had not finished when the yearbook closed."

    if not bq_deltas:
        bq_text = f"No baseball-quality changes were recorded for {season}."
    else:
        featured = bq_deltas[:3]
        pieces = [
            f"{item.get('name') or 'A nation'} moved from {item.get('from_label')} to {item.get('to_label')}"
            for item in featured
        ]
        more = len(bq_deltas) - len(featured)
        tail = f" {more} more nation{'' if more == 1 else 's'} also moved." if more else ""
        bq_text = f"Notable baseball-quality moves in {season}: {'; '.join(pieces)}.{tail}"

    if top_ops:
        leader = top_ops[0]
        try:
            ops_value = f"{float(leader.get('ops') or 0):.3f}"
        except (TypeError, ValueError):
            ops_value = str(leader.get("ops"))
        leaders = (
            f"{leader.get('player_name') or 'A hitter'} posted the year's best OPS ({ops_value})."
        )
    else:
        leaders = f"No qualified OPS line was available for {season}."
    if top_war:
        war_leader = top_war[0]
        leaders += (
            f" {war_leader.get('player_name') or 'A player'} led Wins Above Replacement "
            f"({war_leader.get('war')})."
        )
    else:
        leaders += " Wins Above Replacement was not published for this season."

    overview = (
        f"The {season} yearbook records {league_n} league champion{_plural(league_n)}, "
        f"{award_n} award{_plural(award_n)}, "
        f"and {len(bq_deltas)} baseball-quality move{_plural(len(bq_deltas))}."
    )
    return {
        "overview": overview,
        "champions": champions,
        "awards": awards_text,
        "world_cup": cup_text,
        "bq": bq_text,
        "leaders": leaders,
    }


def build_yearbook_payload(
    db: Session,
    season: int,
    *,
    bq_deltas: list[dict] | None = None,
) -> dict[str, Any] | None:
    """Compose a yearbook from archives that exist at the season boundary."""
    league_rows = list(
        db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season == season)).all()
    )
    league_champions: list[dict] = []
    for row in league_rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        champion = _league_champion(payload)
        if champion:
            league_champions.append(champion)

    awards = [_award_snapshot(item) for item in list_season_awards(db, season=season)]
    world_cup = _world_cup_snapshot(db, season)
    deltas = list(bq_deltas or [])
    top_ops = _leader_rows(db, season, column="ops", limit=_OPS_LEADER_LIMIT)
    war_available = "war" in PlayerSeasonStats.__table__.columns
    top_war = _leader_rows(db, season, column="war", limit=_WAR_LEADER_LIMIT) if war_available else None

    if not (league_rows or awards or world_cup or deltas or top_ops or top_war):
        return None

    blurbs = _blurbs(
        season=season,
        league_champions=league_champions,
        awards=awards,
        world_cup=world_cup,
        bq_deltas=deltas,
        top_ops=top_ops,
        top_war=top_war,
    )
    return {
        "kind": "yearbook",
        "season": season,
        "frozen": True,
        "league_champions": league_champions,
        "awards": awards,
        "world_cup": world_cup,
        "bq_deltas": deltas,
        "top_ops": top_ops,
        "top_war": top_war,
        "top_war_available": war_available,
        "blurbs": blurbs,
    }


def write_yearbook_snapshot(
    db: Session,
    season: int,
    *,
    bq_summary: dict | None = None,
) -> YearbookSnapshot | None:
    """Upsert the frozen yearbook for one completed season.

    When ``bq_summary`` is omitted, baseball-quality deltas already stored on
    this season's snapshot are kept. A later read never calls this.
    """
    from backend.sim_clock import is_in_world_season

    if not is_in_world_season(season):
        return None
    existing = db.scalar(select(YearbookSnapshot).where(YearbookSnapshot.season == season))
    if bq_summary is None and existing is not None and isinstance(existing.payload, dict):
        bq_deltas = list(existing.payload.get("bq_deltas") or [])
    else:
        bq_deltas = _bq_deltas_from_summary(bq_summary)

    payload = build_yearbook_payload(db, season, bq_deltas=bq_deltas)
    if payload is None:
        return existing if existing is not None and _stored_payload(existing.payload) else None

    if existing is None:
        existing = YearbookSnapshot(season=season, payload=payload)
        db.add(existing)
    else:
        existing.payload = payload
    db.flush()
    return existing


def get_yearbook(db: Session, season: int, *, backfill: bool = True) -> dict[str, Any] | None:
    """Return the stored yearbook. Missing rows may be written once; existing rows are not rebuilt."""
    from backend.sim_clock import is_in_world_season

    if not is_in_world_season(season):
        return None
    row = db.scalar(select(YearbookSnapshot).where(YearbookSnapshot.season == season))
    stored = _stored_payload(row.payload if row is not None else None)
    if stored is not None:
        return stored
    if not backfill:
        return None
    written = write_yearbook_snapshot(db, season)
    if written is None:
        return None
    payload = _stored_payload(written.payload)
    if payload is None:
        return None
    _mark_yearbook_persist(db)
    return payload


def list_yearbook_seasons(db: Session) -> list[int]:
    """Seasons that already have a frozen yearbook (newest first)."""
    from backend.sim_clock import EPOCH_YEAR

    return [
        int(season)
        for season in db.scalars(
            select(YearbookSnapshot.season)
            .where(YearbookSnapshot.season >= EPOCH_YEAR)
            .order_by(YearbookSnapshot.season.desc())
        ).all()
        if season is not None
    ]
