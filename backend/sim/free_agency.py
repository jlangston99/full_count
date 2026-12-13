"""
FILE GUIDE — offseason free agency (SIM-224 / SIM-516 / SIM-518)
===============================================================
What this file does:
    After retirements, unsigned active pros sit in a free-agent pool.
    Top clubs shop first: league prestige, then Culture, then hole count
    (club id breaks ties). Each hole picks the free agent with the highest
    offer utility for that club (hard nos veto; soft nos penalize). Ties
    break by overall, then id. Stars (current overall 70+) weight prestige
    and Culture more at scoring time.
    A new player is generated only when the pool has nobody eligible.
    The commissioner can force a signing or a release.
    AI pool signings persist a compact payload.why highlight (top deciding
    factor vs best rejected club offer) for the offseason summary UI.

Who calls it:
    The offseason apply step after the trade window (pool is normalized
    before trades; signings run after), POST /api/transactions/override/sign.
    GET /api/players/free-agents reads the same pool.

Out of scope: multi-round bidding, in-season waivers, full negotiation UI.
There is no draft. Amateurs past the youth window enter this pool.
"""

from __future__ import annotations

import random
from typing import Any, Mapping

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import League, Nation, Player, PlayerSeasonStats, PlayerSkills, Team, TransactionLog
from backend.sql_chunks import iter_id_chunks
from backend.sim.career_curve import AMATEUR_POOL_MAX_AGE
from backend.sim.free_agent_offers import list_offers_for_season, resolve_offer_for_signing
from backend.sim.free_agent_preferences import (
    WEIGHT_KEYS,
    ensure_player_preferences,
    club_culture_inputs,
    culture_score,
    map_legacy_fa_preferences,
    resolve_geography,
    score_offer_utility,
    scoring_weights_for_overall,
)
from backend.transaction_log import log_transaction

# Active unsigned player. In-window amateurs stay 'amateur' until they age out.
FREE_AGENT = "free_agent"
PRO = "pro"
AMATEUR = "amateur"
RETIRED = "retired"

FACTOR_LABELS: dict[str, str] = {
    "hometown": "Hometown",
    "money": "Money",
    "years": "Years",
    "aav": "AAV",
    "league_prestige": "League prestige",
    "culture": "Culture",
}


def derive_top_factor(
    weights: Mapping[str, Any] | None,
    winner_scores: Mapping[str, Any] | None,
    runner_up_scores: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Pick the deciding utility factor for a signing highlight (SIM-518).

    With a runner-up offer: largest positive ``weight * (winner - runner_up)``.
    If every delta is non-positive (or there is only one viable offer), fall
    back to the largest ``weight * winner_score``. Ties follow ``WEIGHT_KEYS``
    order. Missing/zero data yields no highlight.
    """
    if not isinstance(weights, Mapping) or not isinstance(winner_scores, Mapping):
        return None
    weight_map = {key: max(0.0, float(weights.get(key) or 0.0)) for key in WEIGHT_KEYS}
    winner_map = {key: float(winner_scores.get(key) or 0.0) for key in WEIGHT_KEYS}
    has_runner = isinstance(runner_up_scores, Mapping) and any(
        key in runner_up_scores for key in WEIGHT_KEYS
    )
    runner_map = (
        {key: float(runner_up_scores.get(key) or 0.0) for key in WEIGHT_KEYS}
        if has_runner
        else None
    )

    best_key: str | None = None
    best_margin: float | None = None
    used_runner = runner_map is not None
    for key in WEIGHT_KEYS:
        weight = weight_map[key]
        if runner_map is not None:
            margin = weight * (winner_map[key] - runner_map[key])
        else:
            margin = weight * winner_map[key]
        if margin <= 0:
            continue
        if best_margin is None or margin > best_margin:
            best_margin = margin
            best_key = key

    # Soft-nos / total-utility ties can leave every component delta <= 0 even
    # when a winner exists. Fall back to the single-offer highlight so utility
    # signs still surface a deciding factor for the UI.
    if best_key is None and runner_map is not None:
        used_runner = False
        for key in WEIGHT_KEYS:
            margin = weight_map[key] * winner_map[key]
            if margin <= 0:
                continue
            if best_margin is None or margin > best_margin:
                best_margin = margin
                best_key = key

    if best_key is None or best_margin is None:
        return None

    top: dict[str, Any] = {
        "key": best_key,
        "label": FACTOR_LABELS.get(best_key, best_key.replace("_", " ").title()),
        "weight": round(weight_map[best_key], 6),
        "winner_score": round(winner_map[best_key], 6),
        "margin": round(best_margin, 6),
    }
    if used_runner and runner_map is not None:
        top["runner_up_score"] = round(runner_map[best_key], 6)
    return top


def build_signing_why(
    *,
    kind: str,
    weights: Mapping[str, Any] | None = None,
    winner_components: Mapping[str, Any] | None = None,
    runner_up_components: Mapping[str, Any] | None = None,
    runner_up_team_id: int | None = None,
    runner_up_label: str | None = None,
) -> dict[str, Any]:
    """Build the compact ``payload.why`` object stored on a sign row."""
    top_factor = None
    if kind == "utility":
        top_factor = derive_top_factor(weights, winner_components, runner_up_components)
    why: dict[str, Any] = {"kind": kind, "top_factor": top_factor}
    if runner_up_team_id is not None:
        why["runner_up_team_id"] = int(runner_up_team_id)
    if runner_up_label:
        why["runner_up"] = str(runner_up_label)
    return why


def signing_detail_from_row(
    row: TransactionLog,
    *,
    player: Player | None = None,
    team: Team | None = None,
) -> dict[str, Any]:
    """Summarize one sign transaction for the post-confirm offseason response."""
    payload = row.payload if isinstance(row.payload, dict) else {}
    why = payload.get("why") if isinstance(payload.get("why"), dict) else {}
    top = why.get("top_factor") if isinstance(why.get("top_factor"), dict) else None
    slim_top = None
    if top:
        slim_top = {
            "key": top.get("key"),
            "label": top.get("label"),
            "weight": top.get("weight"),
            "margin": top.get("margin"),
        }
    player_name = player.name if player is not None else None
    if not player_name and isinstance(row.headline, str) and " signed by " in row.headline:
        player_name = row.headline.split(" signed by ", 1)[0]
    team_label = _club_label(team) if team is not None else None
    position = payload.get("position")
    if position is None and player is not None:
        position = player.position
    detail: dict[str, Any] = {
        "transaction_id": row.id,
        "player_id": row.player_id,
        "player": player_name,
        "position": position,
        "team_id": row.team_id,
        "team": team_label,
        "kind": why.get("kind"),
        "top_factor": slim_top,
    }
    if why.get("runner_up_team_id") is not None:
        detail["runner_up_team_id"] = why.get("runner_up_team_id")
    if why.get("runner_up"):
        detail["runner_up"] = why.get("runner_up")
    return detail


def enter_amateurs_into_free_agency(
    db: Session, rng: random.Random | None = None
) -> int:
    """Move unsigned amateurs past the youth window into the free-agent pool.

    Players stay amateur through U21 so youth events still see them. There is
    no draft board, draft order, or pick. This does not write a transaction.
    Preference defaults are attached before the player becomes signable.
    Returns how many amateurs newly entered the pool.
    """
    amateurs = db.scalars(
        select(Player).where(
            Player.team_id.is_(None),
            Player.is_active.is_(True),
            Player.player_status == AMATEUR,
            Player.age > AMATEUR_POOL_MAX_AGE,
        )
    ).all()
    for player in amateurs:
        ensure_player_preferences(player, rng=rng)
        player.player_status = FREE_AGENT
    if amateurs:
        db.flush()
    return len(amateurs)


def normalize_free_agent_pool(
    db: Session, rng: random.Random | None = None
) -> int:
    """Move unsigned active pros into the pool.

    In-window amateurs and retired players are left alone. A free agent who
    already has a club is treated as a pro. Unsigned players are backfilled
    with preference defaults before they can sign. Returns how many pros
    newly entered the pool.
    """
    unsigned = db.scalars(
        select(Player).where(
            Player.team_id.is_(None),
            Player.is_active.is_(True),
            Player.player_status.notin_((FREE_AGENT, AMATEUR, RETIRED)),
        )
    ).all()
    for player in unsigned:
        ensure_player_preferences(player, rng=rng)
        player.player_status = FREE_AGENT

    # Existing unsigned free_agent rows may also be legacy; reading/backfilling
    # them here means one normalization pass makes the whole pool persistable.
    existing_free_agents = db.scalars(
        select(Player).where(
            Player.team_id.is_(None),
            Player.is_active.is_(True),
            Player.player_status == FREE_AGENT,
        )
    ).all()
    for player in existing_free_agents:
        ensure_player_preferences(player, rng=rng)

    misplaced = db.scalars(
        select(Player).where(
            Player.team_id.is_not(None),
            Player.is_active.is_(True),
            Player.player_status == FREE_AGENT,
        )
    ).all()
    for player in misplaced:
        player.player_status = PRO

    if unsigned or existing_free_agents or misplaced:
        db.flush()
    return len(unsigned)


def query_free_agents(
    db: Session,
    *,
    position: str | None = None,
    nation_id: int | None = None,
    min_overall: int | None = None,
    season: int | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict]:
    """Unsigned active pros: team_id NULL, player_status free_agent, is_active."""
    query = select(Player).where(
        Player.team_id.is_(None),
        Player.is_active.is_(True),
        Player.player_status == FREE_AGENT,
    )
    if position:
        query = query.where(Player.position == position.strip().upper())
    if nation_id is not None:
        query = query.where(Player.nation_id == int(nation_id))
    players = list(db.scalars(query.order_by(Player.name, Player.id)).all())
    if not players:
        return []

    overalls = _overalls(db, players, season)
    nation_ids = {player.nation_id for player in players if player.nation_id is not None}
    nation_ids.update(
        player.secondary_nation_id
        for player in players
        if getattr(player, "secondary_nation_id", None) is not None
    )
    nations = {
        row.id: row
        for row in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    } if nation_ids else {}

    rows: list[dict] = []
    changed = False
    for player in players:
        # Legacy/unsigned rows from old saves may predate SIM-514. Attach the
        # profile on read so the free-agent API always returns preference data.
        if not getattr(player, "fa_preferences", None):
            ensure_player_preferences(player)
            changed = True
        overall = overalls.get(player.id)
        if min_overall is not None and (overall is None or int(overall) < int(min_overall)):
            continue
        nation = nations.get(player.nation_id) if player.nation_id else None
        secondary_id = getattr(player, "secondary_nation_id", None)
        secondary = nations.get(secondary_id) if secondary_id else None
        rows.append(
            {
                "id": player.id,
                "name": player.name,
                "position": player.position,
                "age": player.age,
                "overall": overall,
                "nation_id": player.nation_id,
                "nation_name": nation.name if nation else None,
                "secondary_nation_id": secondary_id,
                "secondary_nationality": secondary.name if secondary else None,
                "birth_city": getattr(player, "birth_city", None),
                "birth_state": getattr(player, "birth_state", None),
                "team_id": None,
                "player_status": player.player_status,
                "fa_preferences": map_legacy_fa_preferences(player.fa_preferences),
                "is_active": True,
            }
        )
    if changed:
        db.flush()
        # get_db() commits request-end backfills when this flag is present.
        db.info["pending_fa_preferences_backfill"] = True
    rows.sort(key=lambda row: (-(row["overall"] if row["overall"] is not None else -1), row["name"], row["id"]))
    start = max(0, int(offset))
    stop = start + max(0, int(limit))
    page = rows[start:stop]
    # Batch-load saved offers for only the returned page (read-only exposure).
    from backend.sim.free_agent_offers import offers_by_player_for_ids

    offers_by_player = offers_by_player_for_ids(
        db, [row["id"] for row in page], season=season
    )
    for row in page:
        row["fa_offers"] = offers_by_player.get(row["id"], [])
    return page


def prime_free_agency_lookups(db: Session, season: int) -> None:
    """Prefetch offers, nations, and prior-club rows for Confirm FA scoring."""
    season_value = int(season)
    offers = {
        (int(offer.team_id), int(offer.player_id)): offer
        for offer in list_offers_for_season(db, season_value)
    }
    db.info["fa_offers"] = {"season": season_value, "by_pair": offers}

    nations = {nation.id: nation for nation in db.scalars(select(Nation)).all()}
    nations_by_country = {
        (nation.name or "").strip().casefold(): nation
        for nation in nations.values()
        if (nation.name or "").strip()
    }
    prior_teams: dict[int, set[int]] = {}
    for player_id, team_id in db.execute(
        select(PlayerSeasonStats.player_id, PlayerSeasonStats.team_id)
    ):
        if player_id is None or team_id is None:
            continue
        prior_teams.setdefault(int(player_id), set()).add(int(team_id))
    db.info["fa_geo"] = {
        "nations": nations,
        "nations_by_country": nations_by_country,
        "prior_teams": prior_teams,
    }
    db.info["fa_clubs"] = [
        team
        for team in db.scalars(select(Team).order_by(Team.id)).all()
        if team.league_id is not None
    ]
    db.info["fa_leagues"] = {league.id: league for league in db.scalars(select(League)).all()}
    _prime_free_agent_pool(db, season_value)


def run_free_agency(
    db: Session,
    season: int,
    rng: random.Random | None = None,
    *,
    allow_generate: bool = True,
) -> dict:
    """Offseason signing by offer utility. Does not commit.

    Clubs shop in soccer-market order: higher league prestige first, then
    Culture, then more holes, then lower club id. Elite clubs in the top
    leagues fill from the best remaining free agents; lesser leagues fill
    from whoever is left. Each hole takes the free agent with the highest
    utility for that club's offer (hard nos veto). Generator debuts run
    only when ``allow_generate`` is true and no eligible free agent remains
    for that position. The offseason hook uses a pool-only pass before
    trades, then a generating pass after.
    """
    from backend.names_parser import get_name_generator
    from backend.sim.development import _fill_team_roster

    rng = rng or random.Random()
    season = int(season)
    amateurs_entered = enter_amateurs_into_free_agency(db, rng=rng)
    entered = normalize_free_agent_pool(db, rng=rng)
    prime_free_agency_lookups(db, season)
    generator = get_name_generator()
    max_tx_before = int(db.scalar(select(func.max(TransactionLog.id))) or 0)

    cached_clubs = db.info.get("fa_clubs")
    teams = cached_clubs if isinstance(cached_clubs, list) else [
        team
        for team in db.scalars(select(Team).order_by(Team.id)).all()
        if team.league_id is not None
    ]
    leagues = db.info.get("fa_leagues") or {
        league.id: league for league in db.scalars(select(League)).all()
    }
    # Shop order is stable across the pass: a signing only changes the club
    # that is currently filling, and that club is filled completely before
    # the next one starts.
    ranked = sorted(
        teams,
        key=lambda team: _shop_rank_key(db, team, leagues.get(team.league_id)),
    )

    new_players: list[str] = []
    tally = {"from_pool": 0, "generated": 0}
    for team in ranked:
        holes = _hole_count(db, team.id)
        if holes <= 0:
            continue
        new_players.extend(
            _fill_team_roster(
                db,
                team,
                leagues.get(team.league_id),
                season,
                generator,
                rng,
                tally,
                allow_generate=allow_generate,
            )
        )

    db.flush()
    remaining = len(query_free_agents(db, season=season, limit=100000))
    from_pool = int(tally["from_pool"])
    generated = int(tally["generated"])
    sign_rows = list(
        db.scalars(
            select(TransactionLog)
            .where(
                TransactionLog.event_type == "sign",
                TransactionLog.season == season,
                TransactionLog.id > max_tx_before,
            )
            .order_by(TransactionLog.id)
        ).all()
    )
    player_ids = {row.player_id for row in sign_rows if row.player_id is not None}
    team_ids = {row.team_id for row in sign_rows if row.team_id is not None}
    players_by_id = {}
    for chunk in iter_id_chunks(player_ids):
        for row in db.scalars(select(Player).where(Player.id.in_(chunk))).all():
            players_by_id[row.id] = row
    teams_by_id = {}
    for chunk in iter_id_chunks(team_ids):
        for row in db.scalars(select(Team).where(Team.id.in_(chunk))).all():
            teams_by_id[row.id] = row
    signing_details = [
        signing_detail_from_row(
            row,
            player=players_by_id.get(row.player_id) if row.player_id else None,
            team=teams_by_id.get(row.team_id) if row.team_id else None,
        )
        for row in sign_rows
    ]
    return {
        "season": season,
        "amateurs_entered": amateurs_entered,
        "entered_pool": entered,
        "from_pool": from_pool,
        "generated": generated,
        "signings": from_pool + generated,
        "signing_details": signing_details,
        "new_players": new_players,
        "remaining_free_agents": remaining,
        "allow_generate": bool(allow_generate),
    }


def take_free_agent_for_hole(
    db: Session,
    team: Team,
    position: str,
    season: int,
    *,
    league: League | None = None,
) -> str | None:
    """Sign the highest-utility free agent at ``position``. None if none eligible."""
    selected = select_free_agent_for_hole(
        db, team, position, season, league=league
    )
    if selected is None:
        return None
    player, breakdown, meta = selected
    prefs = _prefs_for_signing(db, player)
    overall = _overalls(db, [player], int(season)).get(player.id)
    if league is None and team.league_id is not None:
        league = db.get(League, team.league_id)
    offer = resolve_offer_for_signing(db, team, player, int(season), league=league)
    geo = resolve_geography(db, player, team, league)
    breakdown = score_offer_utility(prefs, offer, geo, overall=overall)
    runner_up = _best_rejected_offer_for_player(
        db, player, team, int(season), prefs=prefs, league_by_id=None, overall=overall
    )
    runner_team = runner_up[0] if runner_up else None
    runner_breakdown = runner_up[1] if runner_up else None
    why = build_signing_why(
        kind="utility",
        weights=scoring_weights_for_overall(prefs.weights, overall).to_dict(),
        winner_components=breakdown.components,
        runner_up_components=runner_breakdown.components if runner_breakdown else None,
        runner_up_team_id=runner_team.id if runner_team else None,
        runner_up_label=_club_label(runner_team) if runner_team else None,
    )
    signed = sign_player(
        db,
        player,
        team,
        int(season),
        source="ai",
        decision={
            "offer": breakdown.offer.to_dict(),
            "utility": breakdown.to_payload(),
            "vetoes_skipped": meta.get("vetoes_skipped", []),
            "selected_over_overall": bool(meta.get("selected_over_overall")),
            "why": why,
        },
    )
    return signed["name_label"]


def select_free_agent_for_hole(
    db: Session,
    team: Team,
    position: str,
    season: int,
    *,
    league: League | None = None,
) -> tuple[Player, Any, dict[str, Any]] | None:
    """Pick the free agent with max offer utility for this club/hole.

    Ties: utility desc, overall desc, player id asc. Hard-no vetoes never sign.
    Star weight scaling is applied when comparing clubs for one player, not
    when this club compares two free agents on the same offer.
    Returns ``(player, UtilityBreakdown, meta)`` or None when the pool is empty
    or every candidate is vetoed.
    """
    players = _unsigned_free_agents_at(db, position)
    if not players:
        return None

    if league is None and team.league_id is not None:
        league = db.get(League, team.league_id)

    overalls = _overalls(db, players, season)
    scored: list[tuple[float, int, int, Player, Any]] = []
    vetoes_skipped: list[dict[str, Any]] = []
    for player in players:
        prefs = _prefs_for_signing(db, player)
        offer = resolve_offer_for_signing(
            db, team, player, int(season), league=league
        )
        geo = resolve_geography(db, player, team, league)
        overall = int(overalls.get(player.id) or 0)
        # Compare free agents on stored mixed weights so a star is not
        # outscored by a role player on the same club offer. Star prestige /
        # Culture scaling still applies to hometown pull and to the later
        # club-vs-club why-signed comparison.
        breakdown = score_offer_utility(
            prefs, offer, geo, overall=overall, scale_star_weights=False
        )
        if breakdown.vetoed:
            vetoes_skipped.append(
                {
                    "player_id": player.id,
                    "overall": overall,
                    "veto_reasons": list(breakdown.veto_reasons),
                }
            )
            continue
        # Sort key uses -id so higher id loses ties (id ascending).
        scored.append((float(breakdown.utility), overall, -int(player.id), player, breakdown))

    if not scored:
        return None

    scored.sort(reverse=True)
    utility, overall, _neg_id, player, breakdown = scored[0]
    higher_overall_available = any(
        int(overalls.get(other.id) or 0) > overall for other in players if other.id != player.id
    )
    selected_over_overall = higher_overall_available or any(
        int(item["overall"]) > overall for item in vetoes_skipped
    )
    return (
        player,
        breakdown,
        {
            "vetoes_skipped": vetoes_skipped,
            "selected_over_overall": selected_over_overall,
            "utility": utility,
        },
    )


def sign_player(
    db: Session,
    player: Player,
    team: Team,
    season: int,
    *,
    source: str,
    decision: dict[str, Any] | None = None,
) -> dict:
    """Put ``player`` on ``team`` as a pro and write a sign transaction."""
    if team.league_id is None:
        raise ValueError("Free agents sign with club teams.")
    if player.team_id == team.id and getattr(player, "player_status", PRO) == PRO:
        raise ValueError(f"{player.name} is already on this club.")
    season = int(season)
    overall = _overalls(db, [player], season).get(player.id)
    nation_name = _nation_name(db, player)
    from backend.roster_limits import RosterLimitError, enforce_sign_onto_team

    try:
        enforce_sign_onto_team(db, team, player)
    except RosterLimitError as exc:
        raise ValueError(str(exc)) from exc
    player.team_id = team.id
    player.player_status = PRO
    player.is_active = True
    _set_season_team(db, player.id, season, team.id)
    _drop_free_agent_from_pool(db, player)

    team_label = _club_label(team)
    headline = f"{player.name} signed by {team_label}"
    if len(headline) > 255:
        headline = headline[:252] + "..."
    detail = f"Free agent signing at {player.position}"
    if nation_name:
        detail = f"{detail} · {nation_name}"
    if source == "commissioner":
        detail = f"Commissioner signing · {detail}"
    payload: dict[str, Any] = {
        "position": player.position,
        "nation": nation_name,
        "overall": overall,
        "action": "sign",
    }
    if decision:
        if decision.get("offer") is not None:
            payload["offer"] = decision["offer"]
        if decision.get("utility") is not None:
            payload["utility"] = decision["utility"]
        if decision.get("vetoes_skipped"):
            payload["vetoes_skipped"] = decision["vetoes_skipped"]
        if "selected_over_overall" in decision:
            payload["selected_over_overall"] = bool(decision["selected_over_overall"])
        if isinstance(decision.get("why"), dict):
            payload["why"] = decision["why"]
    row = log_transaction(
        db,
        season=season,
        event_type="sign",
        headline=headline,
        detail=detail,
        team_id=team.id,
        player_id=player.id,
        nation_id=player.nation_id,
        payload=payload,
        source=source,
    )
    db.flush()
    label = f"{player.name} ({nation_name})" if nation_name else player.name
    return {
        "transaction_id": row.id,
        "headline": headline,
        "detail": detail,
        "season": season,
        "player_id": player.id,
        "team_id": team.id,
        "action": "sign",
        "name_label": label,
        "payload": row.payload if isinstance(row.payload, dict) else {},
    }


def release_to_free_agency(db: Session, player: Player, season: int, *, source: str) -> dict:
    """Clear the club assignment and mark an active pro as a free agent."""
    if not player.is_active:
        raise ValueError("Inactive players cannot enter free agency.")
    if getattr(player, "player_status", PRO) == "amateur":
        raise ValueError("Amateurs are not free agents.")
    if player.team_id is None and getattr(player, "player_status", None) == FREE_AGENT:
        raise ValueError(f"{player.name} is already a free agent.")

    season = int(season)
    former_team_id = player.team_id
    team = db.get(Team, former_team_id) if former_team_id else None
    team_label = _club_label(team) if team else "Free agent"
    player.team_id = None
    player.player_status = FREE_AGENT
    player.is_active = True
    _set_season_team(db, player.id, season, None)

    headline = f"{player.name} released to free agency"
    detail = f"Released by {team_label} · {player.position}"
    if source == "commissioner":
        detail = f"Commissioner release · {detail}"
    row = log_transaction(
        db,
        season=season,
        event_type="release",
        headline=headline,
        detail=detail,
        team_id=former_team_id,
        player_id=player.id,
        nation_id=player.nation_id,
        payload={
            "position": player.position,
            "action": "release",
            "former_team_id": former_team_id,
        },
        source=source,
    )
    db.flush()
    return {
        "transaction_id": row.id,
        "headline": headline,
        "detail": detail,
        "season": season,
        "player_id": player.id,
        "team_id": None,
        "action": "release",
        "payload": row.payload if isinstance(row.payload, dict) else {},
    }


def apply_sign_override(
    db: Session,
    *,
    player_id: int,
    action: str,
    season: int,
    team_id: int | None = None,
) -> dict:
    """Commissioner force-sign or release. Raises ValueError on a bad request."""
    action_name = str(action or "").strip().lower()
    if action_name not in {"sign", "release"}:
        raise ValueError("action must be 'sign' or 'release'.")
    player = db.get(Player, int(player_id))
    if player is None:
        raise ValueError("Player not found.")
    if not player.is_active:
        raise ValueError("Inactive players cannot be signed or released.")
    if getattr(player, "player_status", PRO) == "amateur":
        raise ValueError("Amateurs are not free agents.")

    if action_name == "release":
        return release_to_free_agency(db, player, int(season), source="commissioner")

    if team_id is None:
        raise ValueError("team_id is required to sign a player.")
    team = db.get(Team, int(team_id))
    if team is None:
        raise ValueError("Club not found.")
    return sign_player(db, player, team, int(season), source="commissioner")


def _best_rejected_offer_for_player(
    db: Session,
    player: Player,
    winning_team: Team,
    season: int,
    *,
    prefs: Any | None = None,
    league_by_id: dict[int, League] | None = None,
    overall: int | None = None,
) -> tuple[Team, Any] | None:
    """Highest-utility non-vetoed offer from another club (best rejected)."""
    profile = prefs or _prefs_for_signing(db, player)
    if overall is None:
        overall = _overalls(db, [player], int(season)).get(player.id)
    leagues = league_by_id or db.info.get("fa_leagues") or {
        league.id: league for league in db.scalars(select(League)).all()
    }
    cached_clubs = db.info.get("fa_clubs")
    source_clubs = cached_clubs if isinstance(cached_clubs, list) else [
        team
        for team in db.scalars(select(Team).order_by(Team.id)).all()
        if team.league_id is not None
    ]
    other_clubs = [team for team in source_clubs if team.id != winning_team.id]
    best: tuple[float, int, Team, Any] | None = None
    for club in other_clubs:
        league = leagues.get(club.league_id) if club.league_id is not None else None
        offer = resolve_offer_for_signing(db, club, player, int(season), league=league)
        geo = resolve_geography(db, player, club, league)
        breakdown = score_offer_utility(profile, offer, geo, overall=overall)
        if breakdown.vetoed:
            continue
        candidate = (float(breakdown.utility), -int(club.id), club, breakdown)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    if best is None:
        return None
    return best[2], best[3]


def _best_free_agent(db: Session, position: str, season: int) -> Player | None:
    players = _unsigned_free_agents_at(db, position)
    if not players:
        return None
    overalls = _overalls(db, list(players), season)
    return max(players, key=lambda player: (int(overalls.get(player.id) or 0), -player.id))


def _league_prestige_value(league: League | None) -> int:
    raw = getattr(league, "prestige", 5) if league is not None else 5
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 5
    if not 1 <= value <= 10:
        return 5
    return value


def _shop_rank_key(
    db: Session,
    team: Team,
    league: League | None,
) -> tuple[int, float, int, int]:
    """Top clubs shop first: prestige, Culture, holes, then club id."""
    holes = _hole_count(db, team.id)
    culture = culture_score(*club_culture_inputs(db, team.id))
    return (
        -_league_prestige_value(league),
        -float(culture),
        -int(holes),
        int(team.id),
    )


def _hole_count(db: Session, team_id: int) -> int:
    from collections import Counter

    from backend.sim.development import TARGET_ROSTER_SHAPE

    players = db.scalars(
        select(Player).where(Player.team_id == team_id, Player.is_active.is_(True))
    ).all()
    counts = Counter(player.position for player in players)
    target = Counter(TARGET_ROSTER_SHAPE)
    return sum(max(0, target[position] - counts[position]) for position in target)


def _prime_free_agent_pool(db: Session, season: int) -> None:
    """Load unsigned FAs and overalls once for Confirm hole-fill (SIM-545)."""
    players = list(
        db.scalars(
            select(Player).where(
                Player.team_id.is_(None),
                Player.is_active.is_(True),
                Player.player_status == FREE_AGENT,
            )
        ).all()
    )
    by_position: dict[str, list[Player]] = defaultdict(list)
    prefs_by_id = {}
    for player in players:
        prefs_by_id[player.id] = ensure_player_preferences(player)
        by_position[str(player.position or "")].append(player)
    db.info["fa_pool"] = {
        "season": int(season),
        "by_position": by_position,
        "overalls": _compute_overalls(db, players, season),
        "prefs": prefs_by_id,
    }


def _unsigned_free_agents_at(db: Session, position: str) -> list[Player]:
    pool = db.info.get("fa_pool")
    if isinstance(pool, dict) and isinstance(pool.get("by_position"), dict):
        return list(pool["by_position"].get(position) or [])
    return list(
        db.scalars(
            select(Player).where(
                Player.team_id.is_(None),
                Player.is_active.is_(True),
                Player.player_status == FREE_AGENT,
                Player.position == position,
            )
        ).all()
    )


def _prefs_for_signing(db: Session, player: Player):
    pool = db.info.get("fa_pool")
    cached = pool.get("prefs") if isinstance(pool, dict) else None
    if isinstance(cached, dict) and player.id in cached:
        return cached[player.id]
    prefs = ensure_player_preferences(player)
    if isinstance(cached, dict):
        cached[player.id] = prefs
    return prefs


def _drop_free_agent_from_pool(db: Session, player: Player) -> None:
    pool = db.info.get("fa_pool")
    if not isinstance(pool, dict):
        return
    by_position = pool.get("by_position")
    if not isinstance(by_position, dict):
        return
    bucket = by_position.get(player.position)
    if not bucket:
        return
    by_position[player.position] = [row for row in bucket if row.id != player.id]


def _compute_overalls(db: Session, players: list[Player], season: int | None) -> dict[int, int | None]:
    """Overall for ``season`` when that row exists, otherwise the newest season."""
    overalls: dict[int, int | None] = {player.id: None for player in players}
    if not players:
        return overalls
    best_rank = {player.id: -1 for player in players}
    rows: list[PlayerSkills] = []
    for chunk in iter_id_chunks(player.id for player in players):
        rows.extend(
            db.scalars(select(PlayerSkills).where(PlayerSkills.player_id.in_(chunk))).all()
        )
    preferred = int(season) if season is not None else None
    for row in rows:
        rank = int(row.season)
        if preferred is not None and int(row.season) == preferred:
            rank += 1_000_000
        previous = best_rank.get(row.player_id, -1)
        if rank >= previous:
            best_rank[row.player_id] = rank
            overalls[row.player_id] = int(row.overall) if row.overall is not None else None
    return overalls


def _overalls(db: Session, players: list[Player], season: int | None) -> dict[int, int | None]:
    """Overall for ``season`` when that row exists, otherwise the newest season."""
    pool = db.info.get("fa_pool")
    cached = pool.get("overalls") if isinstance(pool, dict) else None
    if isinstance(cached, dict) and players and all(player.id in cached for player in players):
        return {player.id: cached.get(player.id) for player in players}
    return _compute_overalls(db, players, season)


def _set_season_team(db: Session, player_id: int, season: int, team_id: int | None) -> None:
    row = db.scalar(
        select(PlayerSeasonStats).where(
            PlayerSeasonStats.player_id == player_id,
            PlayerSeasonStats.season == int(season),
        )
    )
    if row is None:
        if team_id is None:
            return
        db.add(PlayerSeasonStats(player_id=player_id, season=int(season), team_id=team_id))
        return
    row.team_id = team_id


def _nation_name(db: Session, player: Player) -> str | None:
    if player.nation_id is None:
        return None
    nation = db.get(Nation, player.nation_id)
    return nation.name if nation else None


def _club_label(team: Team | None) -> str:
    if team is None:
        return "Free agent"
    return f"{team.name} {team.nick_name}".strip()
