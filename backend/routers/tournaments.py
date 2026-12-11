"""
FILE GUIDE — Tournaments (international & postseason events)
============================================================

API area: Create, edit, delete, and inspect tournaments — stages, groups,
qualifier berths, and manual stage simulation.

Example URLs:
  GET    /api/tournaments
  GET    /api/tournaments/{id}                 — slim by default (no game trees)
  GET    /api/tournaments/{id}?include_games=1 — full game trees for every stage
  GET    /api/tournaments/{id}/timeline        — finishes season timeline (SIM-433)
  GET    /api/tournaments/{id}/stages/{n}      — one stage with full games
  GET    /api/tournaments/{id}/stages/{n}/groups/{group_id}
  GET    /api/tournaments/{id}/qualifiers          — outbound berths this event awards
  GET    /api/tournaments/{id}/inbound-qualifiers  — berths feeding into this event
  GET    /api/tournaments/{id}/clone-template   — create-tournament draft, new id on POST
  POST   /api/tournaments
  PATCH  /api/tournaments/{id}
  POST   /api/tournaments/import-csv
  DELETE /api/tournaments/{id}
  DELETE /api/tournaments/bulk
  POST   /api/tournaments/{id}/restart
  POST   /api/tournaments/{id}/sim-stage
  PATCH  /api/tournaments/{id}/qualifiers/{spot_id}
  GET    /api/tournaments/{id}/youth-rosters
  PUT    /api/tournaments/{id}/youth-rosters/{team_id}
  POST   /api/tournaments/{id}/youth-rosters/{team_id}/reset

Who calls it:
  - Tournament.jsx, Calendar.jsx — tournament list and detail with brackets.
  - Home.jsx — slim detail + final stage endpoint for hub bracket.
  - CreateTournament.jsx, EditTournament.jsx — authoring forms.
  - ContextSwitcher — quick jump between tournaments.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.clone_template import build_tournament_clone_template
from backend.creation import (
    create_tournament_from_payload,
    delete_tournament,
    import_tournament_from_csv_text,
    restart_tournament,
    update_tournament_from_payload,
)
from backend.database import SessionLocal, get_db
from backend.models import QualifierSpot, Tournament, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.tournament_detail_cache import (
    clear_tournament_detail_cache,
    get_tournament_detail,
    invalidate_tournament_detail,
    set_tournament_detail,
)
from backend.tournament_entrant_counts import tournament_entrant_counts
from backend.serializers import (
    gac_spot_payload,
    qualifier_spot_payload,
    qualifier_spot_payloads,
    tournament_payload,
    tournament_payloads,
    tournament_stage_payload,
)
from backend.sim.tournament_engine import simulate_bracket_round, simulate_pool_stage
from backend.test_artifacts import is_test_tournament


router = APIRouter(prefix="/api/tournaments", tags=["tournaments"])


def _truthy_query_flag(value: str | bool | int | None) -> bool:
    """Parse include_games-style query flags (1/true/yes)."""
    if value is True or value == 1:
        return True
    if value is False or value is None or value == 0:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


# =============================================================================
# Tournament list & deletion
# =============================================================================


@router.get("/families/{family_key}")
def tournament_family(
    family_key: str,
    season: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Collection hub for a tournament family (Big XII Tables ladder)."""
    from backend.wbl import family_hub_payload

    payload = family_hub_payload(db, family_key.strip().lower(), season=season)
    if payload is None:
        raise HTTPException(status_code=404, detail=f"No tournament family {family_key!r}.")
    return payload


@router.get("")
def list_tournaments(db: Session = Depends(get_db)) -> list[dict]:
    """
    Return all tournaments sorted by season (newest), phase order, then id.

    Tournament index and Calendar sidebar show name, season, type (WBC, GAC,
    league postseason), phase, and entrant counts per card.
    """
    tournaments = [
        tournament
        for tournament in db.scalars(select(Tournament)).all()
        if not is_test_tournament(tournament)
    ]
    from backend.sim.season_schedule import schedule_sort_tuple

    tournaments.sort(key=lambda tournament: (-tournament.season, *schedule_sort_tuple(db, tournament)[1:]))
    # Plain: summary tournament_payload per row — no nested stages here.
    return tournament_payloads(db, tournaments)


@router.delete("/bulk")
def delete_tournaments_bulk(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Delete many tournaments by id list or by "keep these names" rule.

    Admin cleanup: body may include `ids: [1,2,3]` or `keep_names: ["WBC"]` to
    remove everything else. Response lists which ids were actually deleted.
    """
    keep_names = set(payload.get("keep_names") or [])
    tournament_ids = payload.get("ids")
    deleted: list[int] = []

    if tournament_ids is not None:
        targets = [int(tournament_id) for tournament_id in tournament_ids]
    else:
        targets = [
            tournament.id
            for tournament in db.scalars(select(Tournament)).all()
            if tournament.name not in keep_names
        ]

    for tournament_id in targets:
        try:
            delete_tournament(db, tournament_id)
            deleted.append(tournament_id)
        except LookupError:
            continue

    db.commit()
    clear_tournament_detail_cache()
    # Plain: { success, deleted_ids } — ids that were found and removed.
    return {"success": True, "deleted_ids": deleted}


@router.delete("/{tournament_id}")
def delete_tournament_by_id(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Delete one tournament and its stages, games, and qualifier links.

    User confirms on Tournament page; event disappears from list and calendar.
    """
    try:
        delete_tournament(db, tournament_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    invalidate_tournament_detail(tournament_id)
    return {"success": True, "deleted_id": tournament_id}


@router.post("/{tournament_id}/restart")
def restart_tournament_by_id(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Reset live progress for this edition while keeping structure and stage-1 seeds.

    Clears games, runtime stage state, later-stage entries, champion/almanac
    side effects, and outbound berth team assignments. Distinct from Delete.
    """
    from backend.sim.undo import restore_tournament_start_checkpoint

    try:
        restored = restore_tournament_start_checkpoint(tournament_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if restored:
        db.rollback()
        db.close()
        fresh_db = SessionLocal()
        try:
            tournament = fresh_db.get(Tournament, tournament_id)
            if tournament is None:
                raise HTTPException(status_code=404, detail="Tournament not found.")
            fresh_db.commit()
            payload = tournament_payload(tournament, fresh_db)
        finally:
            fresh_db.close()
        invalidate_tournament_detail(tournament_id)
        return payload

    try:
        tournament = restart_tournament(db, tournament_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    db.refresh(tournament)
    invalidate_tournament_detail(tournament_id)
    return tournament_payload(tournament, db)


def _tournament_detail(db: Session, tournament: Tournament, *, include_games: bool = False) -> dict:
    from backend.berth_recipes import berth_recipe_payloads
    from backend.tournament_history import build_tournament_history

    stages = db.scalars(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament.id)
        .order_by(TournamentStage.stage_number)
    ).all()
    stage_counts = tournament_entrant_counts(db, tournament, list(stages))
    return {
        **tournament_payload(tournament, db),
        "games_included": bool(include_games),
        "stages": [
            tournament_stage_payload(
                db,
                stage,
                tournament=tournament,
                stages=list(stages),
                stage_counts=stage_counts,
                include_games=include_games,
            )
            for stage in stages
        ],
        "history": build_tournament_history(db, tournament),
        "berth_recipes": berth_recipe_payloads(db, tournament.id),
    }


# =============================================================================
# Tournament detail & stages
# =============================================================================


@router.get("/{tournament_id}")
def get_tournament(
    tournament_id: int,
    response: Response,
    include_games: str | None = Query(None, description="Set 1/true to include full game trees"),
    db: Session = Depends(get_db),
) -> dict:
    """
    Return tournament header, stages, entries, and standings.

    By default omits full ``bracket_games`` / group ``games`` trees (use
    ``?include_games=1`` or ``GET .../stages/{n}`` for deep game lists).
    Responses are cached briefly in-process and cleared on sim/mutation.
    """
    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    want_games = _truthy_query_flag(include_games)
    cached = get_tournament_detail(tournament_id, include_games=want_games)
    if cached is not None:
        response.headers["X-OOTP-Cache"] = "HIT"
        return cached
    payload = _tournament_detail(db, tournament, include_games=want_games)
    set_tournament_detail(tournament_id, include_games=want_games, payload=payload)
    response.headers["X-OOTP-Cache"] = "MISS"
    return payload


@router.get("/{tournament_id}/timeline")
def get_tournament_timeline(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return multi-team finishes timeline for Tournament Detail (SIM-433).

    Placement mode across same-name editions; includes ``allowed_top_n`` /
    ``default_top_n`` for bracket-aware Top N filtering.
    """
    from backend.tournament_history import build_tournament_timeline

    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    timeline = build_tournament_timeline(db, tournament)
    if timeline is None:
        raise HTTPException(status_code=404, detail="Tournament not found.")
    return timeline


@router.get("/{tournament_id}/stages/{stage_number}")
def get_tournament_stage(tournament_id: int, stage_number: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one stage slice (pools, bracket, or Swiss) by stage number.

    Always includes the full game tree for that stage — used by Home (final
    stage) and Tournament detail when a stage panel is expanded.
    """
    stage = db.scalar(
        select(TournamentStage).where(
            and_(TournamentStage.tournament_id == tournament_id, TournamentStage.stage_number == stage_number)
        )
    )
    if stage is None:
        raise HTTPException(status_code=404, detail="Tournament stage not found.")
    tournament = db.get(Tournament, tournament_id)
    return tournament_stage_payload(db, stage, tournament=tournament, include_games=True)


@router.get("/{tournament_id}/stages/{stage_number}/groups/{group_id}")
def get_tournament_group(tournament_id: int, stage_number: int, group_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one pool/group within a stage (standings + games for that group).

    Drilling into "Pool A" shows only that group's table and match list instead
    of the full stage payload.
    """
    stage = db.scalar(
        select(TournamentStage).where(
            and_(TournamentStage.tournament_id == tournament_id, TournamentStage.stage_number == stage_number)
        )
    )
    group = db.get(TournamentGroup, group_id)
    if stage is None or group is None or group.stage_id != stage.id:
        raise HTTPException(status_code=404, detail="Tournament group not found.")
    tournament = db.get(Tournament, tournament_id)
    payload = tournament_stage_payload(db, stage, tournament=tournament)
    # Plain: extract the one group dict from stage payload's groups array.
    return next((group_payload for group_payload in payload["groups"] if group_payload["id"] == group_id), payload)


# =============================================================================
# Qualifier berths (inbound & outbound)
# =============================================================================


@router.get("/{tournament_id}/qualifiers")
def get_tournament_qualifiers(tournament_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return berths this tournament awards to future events (outbound).

    Edit Tournament "Downstream berths" panel lists spots filled when teams
    finish in qualifying positions (e.g. WBC winner → next Classic).
    """
    spots = list(db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == tournament_id)).all())
    return qualifier_spot_payloads(db, spots)


@router.get("/{tournament_id}/inbound-qualifiers")
def get_inbound_tournament_qualifiers(tournament_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return berths that feed teams into this tournament (inbound).

    Tournament Detail berths section shows which slots are filled, open, or
    auto-assigned from league finish or prior tournament results.
    """
    from backend.qualifier_targets import spots_targeting_tournament
    from backend.models import Tournament

    tournament = db.get(Tournament, tournament_id)
    if tournament is None:
        return []
    spots = spots_targeting_tournament(db, tournament)
    return qualifier_spot_payloads(db, spots)


# =============================================================================
# Create, update, import
# =============================================================================


@router.get("/{tournament_id}/clone-template")
def get_tournament_clone_template(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return a Create Tournament body copied from this event.

    Season is the world clock year. Stages, advancement, and berth recipes copy.
    Entries, games, and series results stay on the source. POST assigns the new id.
    """
    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    return build_tournament_clone_template(db, tournament)


@router.post("")
def create_tournament(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Create a tournament from the JSON body on Create Tournament.

    User sees the new event on the tournament list with stages and entry rules
    as defined in the form (pools, brackets, advancement, berths).
    """
    try:
        tournament = create_tournament_from_payload(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(tournament)
    clear_tournament_detail_cache()
    # Plain: summary payload — use GET /{id} for stage tree.
    return tournament_payload(tournament, db)


@router.get("/{tournament_id}/youth-rosters")
def get_youth_rosters(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """Age-group roster preview. Auto-picks the top amateurs when a nation has no edit yet."""
    from backend.sim.youth_tournaments import roster_preview

    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    try:
        payload = roster_preview(db, tournament)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return payload


@router.put("/{tournament_id}/youth-rosters/{team_id}")
def put_youth_roster(
    tournament_id: int,
    team_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
) -> dict:
    """Replace one nation's U18/U21 roster with the commissioner's player ids."""
    from backend.sim.youth_tournaments import roster_preview, set_commissioner_roster

    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    try:
        set_commissioner_roster(db, tournament, team_id, list(payload.get("player_ids") or []))
        body = roster_preview(db, tournament)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    clear_tournament_detail_cache()
    return body


@router.post("/{tournament_id}/youth-rosters/{team_id}/reset")
def reset_youth_roster(tournament_id: int, team_id: int, db: Session = Depends(get_db)) -> dict:
    """Drop a commissioner edit and auto-pick that nation again."""
    from backend.nation_ratings import nation_id_for_team
    from backend.sim.youth_tournaments import build_age_group_roster, roster_preview

    from backend.models import Team

    tournament = db.get(Tournament, tournament_id)
    if tournament is None or is_test_tournament(tournament):
        raise HTTPException(status_code=404, detail="Tournament not found.")
    team = db.get(Team, team_id)
    nation_id = nation_id_for_team(db, team) if team is not None else None
    if nation_id is None:
        raise HTTPException(status_code=404, detail="National team not found.")
    try:
        build_age_group_roster(db, tournament, nation_id, force=True)
        body = roster_preview(db, tournament)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    clear_tournament_detail_cache()
    return body


@router.patch("/{tournament_id}")
def update_tournament(tournament_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Save tournament edits from Edit Tournament (stages, rules, metadata).

    After save the detail page refreshes with updated structure and berths.
    Returns slim detail (stages without full game trees).
    """
    try:
        tournament = update_tournament_from_payload(db, tournament_id, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(tournament)
    invalidate_tournament_detail(tournament_id)
    return _tournament_detail(db, tournament, include_games=False)


@router.post("/import-csv")
def import_tournament_csv(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Create a tournament by pasting CSV on Create Tournament (import tab).

    Parsed columns become stages, entry rules, and berths; new row appears in
    the tournament list like a form-created event.
    """
    csv_text = payload.get("csv_text") or payload.get("content")
    if not csv_text:
        raise HTTPException(status_code=400, detail="csv_text is required.")
    tournament = import_tournament_from_csv_text(db, csv_text)
    db.commit()
    db.refresh(tournament)
    clear_tournament_detail_cache()
    return tournament_payload(tournament, db)


# =============================================================================
# Simulation & berth assignment
# =============================================================================


@router.post("/{tournament_id}/sim-stage")
def simulate_tournament_stage(tournament_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Simulate the next incomplete stage (pool round, Swiss round, or bracket).

    User sees games in that stage resolve: pool standings update, bracket
    advances, or Swiss pairings complete. Picks engine by stage `format`.
    """
    stage = db.scalar(
        select(TournamentStage)
        .where(and_(TournamentStage.tournament_id == tournament_id, TournamentStage.status != "complete"))
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        raise HTTPException(status_code=404, detail="No incomplete stage found.")
    if stage.format in {"pool_play", "round_robin"}:
        payload = simulate_pool_stage(db, stage.id)
    elif stage.format == "swiss":
        from backend.sim.tournament_engine import simulate_swiss_round

        payload = simulate_swiss_round(db, stage.id)
    elif stage.format == "swiss_pool_race":
        from backend.sim.tournament_engine import simulate_swiss_pool_race_round

        payload = simulate_swiss_pool_race_round(db, stage.id)
    else:
        payload = simulate_bracket_round(db, stage.id)
    db.commit()
    invalidate_tournament_detail(tournament_id)
    # Plain: sim result summary — games played, winners, stage status changes.
    return payload


@router.patch("/{tournament_id}/qualifiers/{spot_id}")
def assign_tournament_qualifier(tournament_id: int, spot_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Manually assign a team to an outbound berth owned by this tournament.

    Validates the spot belongs to this tournament as `source_tournament_id`.
    Body: `{ "team_id": <int> }`. Row shows confirmed team in berths UI.
    """
    spot = db.get(QualifierSpot, spot_id)
    if spot is None or spot.source_tournament_id != tournament_id:
        raise HTTPException(status_code=404, detail="Qualifier spot not found.")
    spot.assigned_team_id = payload["team_id"]
    spot.status = "confirmed"
    spot.fill_state = "in"
    db.commit()
    db.refresh(spot)
    invalidate_tournament_detail(tournament_id)
    return qualifier_spot_payload(db, spot)
