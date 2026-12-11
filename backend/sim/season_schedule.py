"""
FILE GUIDE — Year schedule (SIM-320)
====================================
The year is an ordered list of events, not International/Preseason phase slots.
``advance_next_event`` walks this list. League days still follow scheduled game
dates while the league row is current.

Default migrate order: offseason → cups (legacy phase, then id; Big XII is one
family row) → league → playoffs → GAC. Later years copy the previous year's
order. Off-year events are omitted.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.enums import season_phase_sort_index
from backend.models import CurrentSeasonState, SeasonCalendar, SeasonSchedule, Tournament

KIND_OFFSEASON = "offseason"
KIND_TOURNAMENT = "tournament"
KIND_FAMILY = "family"
KIND_LEAGUE = "league"
KIND_PLAYOFFS = "playoffs"
KIND_GAC = "gac"

CUP_PHASES = {
    "intl_phase_i",
    "intl_phase_ii",
    "intl_phase_iii",
    "preseason_phase_i",
    "preseason_phase_ii",
    "preseason_phase_iii",
}
PLAYOFF_PHASES = {"postseason_i", "playoffs"}
GAC_PHASES = {"postseason_ii", "gac"}
PLAYOFF_TYPES = {"postseason_i", "postseason", "playoff"}
GAC_TYPES = {"gac", "postseason_ii"}

_LEGACY_ALIASES = {"playoffs": "postseason_i"}


def _normalize_phase(phase: str | None) -> str:
    if not phase:
        return ""
    return _LEGACY_ALIASES.get(phase, phase)


def _family_key() -> str:
    from backend.wbl import FAMILY_KEY

    return FAMILY_KEY


def _family_name() -> str:
    from backend.wbl import FAMILY_NAME

    return FAMILY_NAME


def engine_phase_for_kind(kind: str) -> str:
    """Coarse token stored on current_phase so league and offseason branches still run.

    Cups use ``event``. That token is not a calendar phase label.
    """
    if kind == KIND_PLAYOFFS:
        return "postseason_i"
    if kind in {KIND_TOURNAMENT, KIND_FAMILY}:
        return "event"
    return kind


def schedule_rows(db: Session, season: int) -> list[SeasonSchedule]:
    return list(
        db.scalars(
            select(SeasonSchedule)
            .where(SeasonSchedule.season == season)
            .order_by(SeasonSchedule.schedule_index, SeasonSchedule.id)
        ).all()
    )


def current_schedule_row(db: Session, state: CurrentSeasonState) -> SeasonSchedule | None:
    if state.current_schedule_id is None:
        return None
    row = db.get(SeasonSchedule, int(state.current_schedule_id))
    if row is None or int(row.season) != int(state.season):
        return None
    return row


def _season_tournaments(db: Session, season: int) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament).where(Tournament.season == season).order_by(Tournament.id)
        ).all()
    )


def _is_gac(tournament: Tournament) -> bool:
    if tournament.family_key:
        return False
    return (tournament.type or "") in GAC_TYPES or _normalize_phase(tournament.phase) in GAC_PHASES


def _is_playoff(tournament: Tournament) -> bool:
    if tournament.family_key:
        return False
    if _is_gac(tournament):
        return False
    return (tournament.type or "") in PLAYOFF_TYPES or _normalize_phase(tournament.phase) in PLAYOFF_PHASES


def _calendar_has(db: Session, season: int, phase: str) -> bool:
    return (
        db.scalar(
            select(SeasonCalendar.id).where(
                SeasonCalendar.season == season,
                SeasonCalendar.phase == phase,
            )
        )
        is not None
    )


def _cup_sort_key(tournament: Tournament) -> tuple[int, int]:
    return (season_phase_sort_index(tournament.phase), int(tournament.id))


def _spec_from_tournaments(db: Session, season: int) -> list[dict[str, Any]]:
    """Phase-then-id order used to migrate an existing world."""
    tournaments = _season_tournaments(db, season)
    cups = [row for row in tournaments if not _is_playoff(row) and not _is_gac(row)]
    cups.sort(key=_cup_sort_key)
    playoffs = [row for row in tournaments if _is_playoff(row)]
    gacs = [row for row in tournaments if _is_gac(row)]

    specs: list[dict[str, Any]] = [{"kind": KIND_OFFSEASON}]
    seen_families: set[str] = set()
    for tournament in cups:
        family = (tournament.family_key or "").strip()
        if family:
            if family in seen_families:
                continue
            seen_families.add(family)
            specs.append({"kind": KIND_FAMILY, "family_key": family})
            continue
        specs.append({"kind": KIND_TOURNAMENT, "tournament_id": int(tournament.id)})
    specs.append({"kind": KIND_LEAGUE})
    if playoffs or _calendar_has(db, season, "postseason_i"):
        specs.append({"kind": KIND_PLAYOFFS})
    if gacs or _calendar_has(db, season, "gac") or _calendar_has(db, season, "postseason_ii"):
        specs.append({"kind": KIND_GAC})
    return specs


def _identity(tournament: Tournament) -> str:
    from backend.tournament_recurrence import tournament_identity_key

    return tournament_identity_key(tournament)


def _spec_from_prior(db: Session, season: int) -> list[dict[str, Any]] | None:
    """Copy last year's row order. Skip events that do not exist this season."""
    prior_rows = schedule_rows(db, season - 1)
    if not prior_rows:
        return None
    tournaments = _season_tournaments(db, season)
    if not tournaments and not _calendar_has(db, season, "league"):
        return None
    by_identity: dict[str, list[Tournament]] = {}
    for tournament in tournaments:
        by_identity.setdefault(_identity(tournament), []).append(tournament)
    used: set[int] = set()
    specs: list[dict[str, Any]] = []

    def take_identity(key: str) -> Tournament | None:
        for candidate in by_identity.get(key) or []:
            if int(candidate.id) not in used:
                used.add(int(candidate.id))
                return candidate
        return None

    for prior in prior_rows:
        if prior.kind in {KIND_OFFSEASON, KIND_LEAGUE}:
            specs.append({"kind": prior.kind})
            continue
        if prior.kind == KIND_PLAYOFFS:
            if any(_is_playoff(row) for row in tournaments) or _calendar_has(db, season, "postseason_i"):
                specs.append({"kind": KIND_PLAYOFFS})
            continue
        if prior.kind == KIND_GAC:
            if any(_is_gac(row) for row in tournaments) or _calendar_has(db, season, "gac") or _calendar_has(
                db, season, "postseason_ii"
            ):
                specs.append({"kind": KIND_GAC})
            continue
        if prior.kind == KIND_FAMILY:
            family = prior.family_key or ""
            if any((row.family_key or "") == family for row in tournaments):
                specs.append({"kind": KIND_FAMILY, "family_key": family})
                for row in tournaments:
                    if (row.family_key or "") == family:
                        used.add(int(row.id))
            continue
        if prior.kind == KIND_TOURNAMENT and prior.tournament_id is not None:
            source = db.get(Tournament, int(prior.tournament_id))
            if source is None:
                continue
            match = take_identity(_identity(source))
            if match is not None and not _is_playoff(match) and not _is_gac(match) and not match.family_key:
                specs.append({"kind": KIND_TOURNAMENT, "tournament_id": int(match.id)})

    leftovers = [row for row in tournaments if int(row.id) not in used and not _is_playoff(row) and not _is_gac(row)]
    leftovers.sort(key=_cup_sort_key)
    league_at = next((index for index, spec in enumerate(specs) if spec["kind"] == KIND_LEAGUE), len(specs))
    insert_at = league_at
    seen_families: set[str] = {
        str(spec.get("family_key")) for spec in specs if spec["kind"] == KIND_FAMILY and spec.get("family_key")
    }
    for tournament in leftovers:
        family = (tournament.family_key or "").strip()
        if family:
            if family in seen_families:
                continue
            seen_families.add(family)
            specs.insert(insert_at, {"kind": KIND_FAMILY, "family_key": family})
        else:
            specs.insert(insert_at, {"kind": KIND_TOURNAMENT, "tournament_id": int(tournament.id)})
        insert_at += 1
    if not any(spec["kind"] == KIND_PLAYOFFS for spec in specs) and (
        any(_is_playoff(row) for row in tournaments) or _calendar_has(db, season, "postseason_i")
    ):
        specs.append({"kind": KIND_PLAYOFFS})
    if not any(spec["kind"] == KIND_GAC for spec in specs) and (
        any(_is_gac(row) for row in tournaments)
        or _calendar_has(db, season, "gac")
        or _calendar_has(db, season, "postseason_ii")
    ):
        specs.append({"kind": KIND_GAC})
    if not any(spec["kind"] == KIND_OFFSEASON for spec in specs):
        specs.insert(0, {"kind": KIND_OFFSEASON})
    if not any(spec["kind"] == KIND_LEAGUE for spec in specs):
        specs.append({"kind": KIND_LEAGUE})
    return specs


def _write_specs(db: Session, season: int, specs: list[dict[str, Any]]) -> list[SeasonSchedule]:
    rows: list[SeasonSchedule] = []
    for index, spec in enumerate(specs):
        row = SeasonSchedule(
            season=season,
            schedule_index=index,
            kind=spec["kind"],
            tournament_id=spec.get("tournament_id"),
            family_key=spec.get("family_key"),
            status="pending",
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def _kind_bucket(phase: str | None) -> str | None:
    phase = _normalize_phase(phase)
    if phase == KIND_OFFSEASON:
        return KIND_OFFSEASON
    if phase == KIND_LEAGUE:
        return KIND_LEAGUE
    if phase in PLAYOFF_PHASES:
        return KIND_PLAYOFFS
    if phase in GAC_PHASES:
        return KIND_GAC
    if phase == "event" or phase in CUP_PHASES:
        return "cup"
    return None


def _row_covers_phase(db: Session, row: SeasonSchedule, phase: str) -> bool:
    phase = _normalize_phase(phase)
    if row.kind == KIND_TOURNAMENT and row.tournament_id is not None:
        tournament = db.get(Tournament, int(row.tournament_id))
        return tournament is not None and _normalize_phase(tournament.phase) == phase
    if row.kind == KIND_FAMILY:
        return (
            db.scalar(
                select(Tournament.id).where(
                    Tournament.season == row.season,
                    Tournament.family_key == row.family_key,
                    Tournament.phase == phase,
                )
            )
            is not None
        )
    return False


def row_for_legacy_phase(db: Session, season: int, phase: str | None, rows: list[SeasonSchedule]) -> SeasonSchedule | None:
    """Pick the schedule row that today's phase clock would be inside."""
    bucket = _kind_bucket(phase)
    if bucket == KIND_OFFSEASON:
        return next((row for row in rows if row.kind == KIND_OFFSEASON), rows[0] if rows else None)
    if bucket == KIND_LEAGUE:
        return next((row for row in rows if row.kind == KIND_LEAGUE), None)
    if bucket == KIND_PLAYOFFS:
        return next((row for row in rows if row.kind == KIND_PLAYOFFS), None)
    if bucket == KIND_GAC:
        return next((row for row in rows if row.kind == KIND_GAC), None)
    if bucket == "cup":
        matches = [row for row in rows if _row_covers_phase(db, row, _normalize_phase(phase))]
        for row in matches:
            if row.kind == KIND_TOURNAMENT and row.tournament_id is not None:
                tournament = db.get(Tournament, int(row.tournament_id))
                if tournament is not None and tournament.status not in {"complete", "upcoming", "pending"}:
                    return row
        for row in matches:
            if row.status != "complete":
                return row
        if matches:
            return matches[0]
        return next((row for row in rows if row.kind in {KIND_TOURNAMENT, KIND_FAMILY}), None)
    return next((row for row in rows if row.kind == KIND_OFFSEASON), rows[0] if rows else None)


def bind_pointer(db: Session, state: CurrentSeasonState, rows: list[SeasonSchedule] | None = None) -> SeasonSchedule | None:
    """Point the clock at the row for the stored phase and mark earlier rows complete."""
    rows = rows if rows is not None else schedule_rows(db, int(state.season))
    if not rows:
        return None
    target = row_for_legacy_phase(db, int(state.season), state.current_phase, rows)
    if target is None:
        target = rows[0]
    for row in rows:
        if row.schedule_index < target.schedule_index:
            row.status = "complete"
        elif row.id == target.id:
            row.status = "in_progress"
        elif row.status != "complete":
            row.status = "pending"
    state.current_schedule_id = target.id
    db.flush()
    return target


def ensure_season_schedule(db: Session, season: int, *, bind: bool = False) -> list[SeasonSchedule]:
    """Create the year list once. Existing rows (including commissioner order) stay."""
    rows = schedule_rows(db, season)
    if not rows:
        specs = _spec_from_prior(db, season) or _spec_from_tournaments(db, season)
        rows = _write_specs(db, season, specs)
        db.info.pop("schedule_sort_cache", None)
    if bind:
        state = db.get(CurrentSeasonState, 1)
        if state is not None and int(state.season) == int(season) and state.current_schedule_id is None:
            bind_pointer(db, state, rows)
            rows = schedule_rows(db, season)
    return rows


def pointer_matches(db: Session, row: SeasonSchedule, phase: str | None) -> bool:
    bucket = _kind_bucket(phase)
    if bucket is None:
        return True
    if bucket == "cup":
        if row.kind == KIND_FAMILY:
            return True
        if row.kind != KIND_TOURNAMENT:
            return False
        phase_name = _normalize_phase(phase)
        if phase_name == "event":
            return True
        return _row_covers_phase(db, row, phase_name)
    return row.kind == bucket


def prepare_advance(db: Session, state: CurrentSeasonState) -> SeasonSchedule | None:
    """Make sure this season has a list and the pointer agrees with a poked phase."""
    ensure_season_schedule(db, int(state.season), bind=state.current_schedule_id is None)
    row = current_schedule_row(db, state)
    if row is None:
        return bind_pointer(db, state)
    if pointer_matches(db, row, state.current_phase):
        return row
    rows = schedule_rows(db, int(state.season))
    target = row_for_legacy_phase(db, int(state.season), state.current_phase, rows)
    if target is None:
        return row
    state.current_schedule_id = target.id
    if target.status != "complete":
        target.status = "in_progress"
    db.flush()
    return target


def activate_row(state: CurrentSeasonState, row: SeasonSchedule) -> None:
    state.current_schedule_id = row.id
    state.current_phase = engine_phase_for_kind(row.kind)
    row.status = "in_progress"
    state.phase_day = 1


def following_open_row(db: Session, row: SeasonSchedule) -> SeasonSchedule | None:
    rows = schedule_rows(db, int(row.season))
    for candidate in rows:
        if candidate.schedule_index > row.schedule_index and candidate.status != "complete":
            return candidate
    return None


def mark_complete_and_activate_next(db: Session, state: CurrentSeasonState) -> SeasonSchedule | None:
    """Close the current row. Return the next open row, or None when the year is over."""
    row = current_schedule_row(db, state)
    if row is None:
        row = prepare_advance(db, state)
    if row is None:
        return None
    row.status = "complete"
    nxt = following_open_row(db, row)
    if nxt is None:
        db.flush()
        return None
    activate_row(state, nxt)
    db.flush()
    return nxt


def focus_new_season(db: Session, state: CurrentSeasonState) -> None:
    """After a year rolls, start at that season's offseason row."""
    rows = ensure_season_schedule(db, int(state.season), bind=False)
    offseason = next((row for row in rows if row.kind == KIND_OFFSEASON), rows[0] if rows else None)
    if offseason is None:
        return
    for row in rows:
        row.status = "pending"
    activate_row(state, offseason)
    state.current_phase = KIND_OFFSEASON
    state.phase_day = 1
    # SIM-339: header Day / Game reset with the new year offseason.
    state.season_progress_day = 0
    db.flush()


def _park_index(row_id: int, occupied: set[int]) -> int:
    """Pick a temporary index that no row in this season currently uses.

    The old park values were ``-(position + 1)``. A later reorder then tried to
    write those same values while another row still held them, and the unique
    ``(season, schedule_index)`` constraint rejected the update.
    """
    candidate = -1_000_000_000 - int(row_id)
    while candidate in occupied:
        candidate -= 1_000_000
    return candidate


def _reindex(db: Session, rows: list[SeasonSchedule]) -> None:
    if not rows:
        return
    season = int(rows[0].season)
    ordered_ids = [int(row.id) for row in rows]
    extras = [row for row in schedule_rows(db, season) if int(row.id) not in set(ordered_ids)]
    full = [*rows, *extras]
    occupied = {int(row.schedule_index) for row in full}
    for row in full:
        parked = _park_index(int(row.id), occupied)
        occupied.discard(int(row.schedule_index))
        occupied.add(parked)
        row.schedule_index = parked
    db.flush()
    for index, row in enumerate(full):
        row.schedule_index = index
    db.flush()
    db.info.pop("schedule_sort_cache", None)


def move_schedule_row(db: Session, season: int, row_id: int, direction: str) -> list[SeasonSchedule]:
    rows = ensure_season_schedule(db, season, bind=True)
    index = next((position for position, row in enumerate(rows) if int(row.id) == int(row_id)), None)
    if index is None:
        raise ValueError("Schedule row not found.")
    step = -1 if direction == "up" else 1
    if direction not in {"up", "down"}:
        raise ValueError("Direction must be up or down.")
    swap = index + step
    if swap < 0 or swap >= len(rows):
        return rows
    rows[index], rows[swap] = rows[swap], rows[index]
    _reindex(db, rows)
    return schedule_rows(db, season)


def reorder_schedule(db: Session, season: int, ordered_ids: list[int]) -> list[SeasonSchedule]:
    rows = ensure_season_schedule(db, season, bind=True)
    by_id = {int(row.id): row for row in rows}
    if set(ordered_ids) != set(by_id):
        raise ValueError("Order must list every event for the season.")
    ordered = [by_id[int(row_id)] for row_id in ordered_ids]
    _reindex(db, ordered)
    return schedule_rows(db, season)


def _represented(db: Session, tournament: Tournament, rows: list[SeasonSchedule]) -> SeasonSchedule | None:
    if tournament.family_key:
        for row in rows:
            if row.kind == KIND_FAMILY and row.family_key == tournament.family_key:
                return row
    if _is_playoff(tournament):
        return next((row for row in rows if row.kind == KIND_PLAYOFFS), None)
    if _is_gac(tournament):
        return next((row for row in rows if row.kind == KIND_GAC), None)
    for row in rows:
        if row.kind == KIND_TOURNAMENT and row.tournament_id == tournament.id:
            return row
    return None


def _parse_insert_after(value: Any) -> tuple[str, int | None]:
    """Return (mode, id). mode is before_league, start, or after."""
    if value is None or value == "" or value == "before_league":
        return "before_league", None
    if value == "start":
        return "start", None
    text = str(value)
    if text.startswith("after:"):
        text = text.split(":", 1)[1]
    try:
        return "after", int(text)
    except (TypeError, ValueError):
        return "before_league", None


def _insert_spec(db: Session, season: int, spec: dict[str, Any], insert_after: Any) -> SeasonSchedule:
    rows = schedule_rows(db, season)
    mode, after_id = _parse_insert_after(insert_after)
    if mode == "start":
        index = 0
    elif mode == "after" and after_id is not None:
        anchor = next((position for position, row in enumerate(rows) if int(row.id) == after_id), None)
        index = len(rows) if anchor is None else anchor + 1
    else:
        index = next((position for position, row in enumerate(rows) if row.kind == KIND_LEAGUE), len(rows))
    pending = SeasonSchedule(
        season=season,
        schedule_index=_park_index(0, {int(row.schedule_index) for row in rows} | {-1_000_000_000}),
        kind=spec["kind"],
        tournament_id=spec.get("tournament_id"),
        family_key=spec.get("family_key"),
        status="pending",
    )
    db.add(pending)
    db.flush()
    rows.insert(index, pending)
    _reindex(db, rows)
    return pending


def place_tournament_on_schedule(db: Session, tournament: Tournament, insert_after: Any = None) -> SeasonSchedule | None:
    """Add a new event to an existing year list. No-op until the list has been migrated."""
    rows = schedule_rows(db, int(tournament.season))
    if not rows:
        return None
    existing = _represented(db, tournament, rows)
    if existing is not None:
        if insert_after not in (None, "", "before_league"):
            _move_existing_after(db, int(tournament.season), existing, insert_after)
        return existing
    if tournament.family_key:
        spec = {"kind": KIND_FAMILY, "family_key": tournament.family_key}
    elif _is_playoff(tournament):
        spec = {"kind": KIND_PLAYOFFS}
    elif _is_gac(tournament):
        spec = {"kind": KIND_GAC}
    else:
        spec = {"kind": KIND_TOURNAMENT, "tournament_id": int(tournament.id)}
    return _insert_spec(db, int(tournament.season), spec, insert_after)


def _move_existing_after(db: Session, season: int, row: SeasonSchedule, insert_after: Any) -> None:
    rows = [item for item in schedule_rows(db, season) if item.id != row.id]
    mode, after_id = _parse_insert_after(insert_after)
    if mode == "start":
        index = 0
    elif mode == "after" and after_id is not None:
        anchor = next((position for position, item in enumerate(rows) if int(item.id) == after_id), None)
        index = len(rows) if anchor is None else anchor + 1
    else:
        index = next((position for position, item in enumerate(rows) if item.kind == KIND_LEAGUE), len(rows))
    rows.insert(index, row)
    _reindex(db, rows)


def row_label(db: Session, row: SeasonSchedule) -> str:
    if row.kind == KIND_OFFSEASON:
        return "Offseason"
    if row.kind == KIND_LEAGUE:
        return "League"
    if row.kind == KIND_PLAYOFFS:
        return "Playoffs"
    if row.kind == KIND_GAC:
        gac = next((item for item in _season_tournaments(db, int(row.season)) if _is_gac(item)), None)
        if gac is not None and gac.name and gac.name != "GAC":
            return "GAC"
        return "GAC"
    if row.kind == KIND_FAMILY:
        if row.family_key == _family_key():
            return _family_name()
        return row.family_key or "Tournament family"
    if row.tournament_id is not None:
        tournament = db.get(Tournament, int(row.tournament_id))
        if tournament is not None:
            return tournament.name
    return "Event"


def row_href(db: Session, row: SeasonSchedule) -> str:
    season = int(row.season)
    if row.kind == KIND_OFFSEASON:
        return "/results/latest"
    if row.kind == KIND_LEAGUE:
        return f"/standings?season={season}"
    if row.kind == KIND_PLAYOFFS:
        return "/tournaments?scope=playoffs"
    if row.kind == KIND_GAC:
        gac = next((item for item in _season_tournaments(db, season) if _is_gac(item)), None)
        if gac is not None:
            return f"/tournaments/{gac.id}"
        return f"/tournaments?season={season}#berths"
    if row.kind == KIND_FAMILY:
        from backend.wbl import FAMILY_KEY, family_directory_href

        if row.family_key == FAMILY_KEY:
            return family_directory_href(season=season)
        return f"/tournaments?season={season}"
    if row.tournament_id is not None:
        return f"/tournaments/{int(row.tournament_id)}"
    return "/calendar"


def row_detail(db: Session, row: SeasonSchedule) -> str | None:
    if row.kind != KIND_GAC:
        return None
    gac = next((item for item in _season_tournaments(db, int(row.season)) if _is_gac(item)), None)
    if gac is not None and gac.name and gac.name not in {"GAC", "Global Assembly of Champions"}:
        return gac.name
    return None


def schedule_payload(db: Session, season: int, *, current_id: int | None = None) -> list[dict[str, Any]]:
    rows = ensure_season_schedule(db, season, bind=True)
    league_calendar = db.scalar(
        select(SeasonCalendar).where(SeasonCalendar.season == season, SeasonCalendar.phase == "league")
    )
    payload = []
    for row in rows:
        item = {
            "id": row.id,
            "season": row.season,
            "schedule_index": row.schedule_index,
            "kind": row.kind,
            "name": row_label(db, row),
            "detail": row_detail(db, row),
            "status": row.status,
            "tournament_id": row.tournament_id,
            "family_key": row.family_key,
            "href": row_href(db, row),
            "current": current_id is not None and int(row.id) == int(current_id),
            "start_day": league_calendar.start_day if league_calendar is not None and row.kind == KIND_LEAGUE else None,
            "end_day": league_calendar.end_day if league_calendar is not None and row.kind == KIND_LEAGUE else None,
        }
        # SIM-457: family calendar rows carry the shared Big XII mark for the header switcher.
        if row.kind == KIND_FAMILY and (row.family_key or "") == _family_key():
            from backend.wbl import FAMILY_LOGO_ABBR, family_logo_fields

            item["abbreviation"] = FAMILY_LOGO_ABBR
            item.update(family_logo_fields())
        payload.append(item)
    return payload


def active_event_fields(db: Session, state: CurrentSeasonState) -> dict[str, Any]:
    ensure_season_schedule(db, int(state.season), bind=state.current_schedule_id is None)
    row = current_schedule_row(db, state)
    if row is None:
        row = bind_pointer(db, state)
    if row is None:
        return {
            "active_event_name": None,
            "schedule_kind": None,
            "current_schedule_id": None,
        }
    return {
        "active_event_name": row_label(db, row),
        "schedule_kind": row.kind,
        "current_schedule_id": row.id,
    }


def next_event_row(db: Session, state: CurrentSeasonState) -> SeasonSchedule | None:
    row = current_schedule_row(db, state)
    if row is None:
        return None
    return following_open_row(db, row)


def schedule_key_for_tournament(db: Session, tournament: Tournament) -> tuple[int, int] | None:
    """(season, schedule_index) for Elo snapshots. Family members share one index."""
    cache = db.info.get("schedule_sort_cache")
    if cache is None:
        cache = _build_sort_cache(db)
        db.info["schedule_sort_cache"] = cache
    found = cache.get(int(tournament.id))
    if found is None:
        return None
    return found[0], found[1]


def schedule_sort_tuple(db: Session, tournament: Tournament) -> tuple[int, int, int]:
    key = schedule_key_for_tournament(db, tournament)
    if key is None:
        return (int(tournament.season or 0), 10**6, int(tournament.id))
    return (key[0], key[1], int(tournament.id))


def _build_sort_cache(db: Session) -> dict[int, tuple[int, int]]:
    cache: dict[int, tuple[int, int]] = {}
    rows = list(db.scalars(select(SeasonSchedule)).all())
    if not rows:
        return cache
    seasons = {int(row.season) for row in rows}
    tournaments = list(db.scalars(select(Tournament).where(Tournament.season.in_(seasons))).all())
    by_season: dict[int, list[Tournament]] = {}
    for tournament in tournaments:
        by_season.setdefault(int(tournament.season), []).append(tournament)
    for row in rows:
        season = int(row.season)
        index = int(row.schedule_index)
        owned = by_season.get(season) or []
        if row.kind == KIND_TOURNAMENT and row.tournament_id is not None:
            cache[int(row.tournament_id)] = (season, index)
        elif row.kind == KIND_FAMILY:
            for tournament in owned:
                if (tournament.family_key or "") == (row.family_key or ""):
                    cache[int(tournament.id)] = (season, index)
        elif row.kind == KIND_PLAYOFFS:
            for tournament in owned:
                if _is_playoff(tournament):
                    cache[int(tournament.id)] = (season, index)
        elif row.kind == KIND_GAC:
            for tournament in owned:
                if _is_gac(tournament):
                    cache[int(tournament.id)] = (season, index)
    return cache


def is_after_league_row(db: Session, state: CurrentSeasonState) -> bool:
    rows = ensure_season_schedule(db, int(state.season), bind=False)
    league = next((row for row in rows if row.kind == KIND_LEAGUE), None)
    current = current_schedule_row(db, state)
    if league is None or current is None:
        return season_phase_sort_index(state.current_phase) > season_phase_sort_index("league")
    return int(current.schedule_index) > int(league.schedule_index)


def wbl_joins_this_season(db: Session, state: CurrentSeasonState) -> bool:
    """True while cups have not started, so a new Big XII ladder can join this year."""
    ensure_season_schedule(db, int(state.season), bind=state.current_schedule_id is None)
    row = current_schedule_row(db, state)
    if row is None:
        return _normalize_phase(state.current_phase) in {"", KIND_OFFSEASON}
    return row.kind == KIND_OFFSEASON


def tournaments_for_row(db: Session, row: SeasonSchedule) -> list[Tournament]:
    """Events this schedule row is responsible for, incomplete ones first by id."""
    season = int(row.season)
    if row.kind == KIND_TOURNAMENT and row.tournament_id is not None:
        tournament = db.get(Tournament, int(row.tournament_id))
        return [tournament] if tournament is not None else []
    owned = _season_tournaments(db, season)
    if row.kind == KIND_FAMILY:
        return sorted(
            [item for item in owned if (item.family_key or "") == (row.family_key or "")],
            key=lambda item: (item.family_tier or 0, item.id),
        )
    if row.kind == KIND_PLAYOFFS:
        return [item for item in owned if _is_playoff(item)]
    if row.kind == KIND_GAC:
        return [item for item in owned if _is_gac(item)]
    return []


def row_work_remaining(db: Session, row: SeasonSchedule) -> bool:
    if row.kind in {KIND_OFFSEASON, KIND_LEAGUE}:
        return row.status != "complete"
    return any(item.status != "complete" for item in tournaments_for_row(db, row))


def _is_wwf_tournament(tournament: Tournament) -> bool:
    abbr = (tournament.abbreviation or "").strip().upper()
    if abbr in {"WWF", "U18"}:
        return True
    return (tournament.age_band or "").strip().lower() == "u18" and abbr in {"WWF", "U18", ""}


def repair_wwf_league_playoff_gac_order(db: Session) -> bool:
    """SIM-350: keep WWF (U18) → League → Playoffs → GAC relative order per year.

    LBL / LBLP in the ticket map to the League and Playoffs schedule rows.
    """
    changed = False
    seasons = {
        int(season)
        for season in db.scalars(select(SeasonSchedule.season).distinct()).all()
        if season is not None
    }
    for season in sorted(seasons):
        ordered = list(schedule_rows(db, season))
        if not ordered:
            continue

        def index_of(kind: str) -> int | None:
            for position, row in enumerate(ordered):
                if row.kind == kind:
                    return position
            return None

        wwf_index = None
        for position, row in enumerate(ordered):
            if row.kind != KIND_TOURNAMENT or row.tournament_id is None:
                continue
            tournament = db.get(Tournament, int(row.tournament_id))
            if tournament is not None and _is_wwf_tournament(tournament):
                wwf_index = position
                break
        league_index = index_of(KIND_LEAGUE)
        playoffs_index = index_of(KIND_PLAYOFFS)
        gac_index = index_of(KIND_GAC)

        chain: list[int] = [
            index
            for index in (wwf_index, league_index, playoffs_index, gac_index)
            if index is not None
        ]
        if len(chain) < 2 or chain == sorted(chain):
            continue

        anchors = [
            ordered[index]
            for index in (wwf_index, league_index, playoffs_index, gac_index)
            if index is not None
        ]
        anchor_ids = {int(row.id) for row in anchors}
        without = [row for row in ordered if int(row.id) not in anchor_ids]
        insert_at = min(chain)
        rebuilt = without[:insert_at] + anchors + without[insert_at:]
        if [int(row.id) for row in rebuilt] == [int(row.id) for row in ordered]:
            continue
        _reindex(db, rebuilt)
        changed = True
    return changed
