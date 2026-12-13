"""
FILE GUIDE — tournament edition history + finishes timeline
===========================================================
Builds the year-by-year history block for a tournament detail page: season,
top-four finishers, and the winner's cumulative title count in that competition.

Also builds GET /api/tournaments/{id}/timeline (SIM-433): multi-team placement
series across same-name editions with bracket-aware allowed_top_n.

3rd / 4th placement rules:
  - Prefer an explicit bronze / deeper final-stage finish when the last stage
    has enough eliminated teams (e.g. double-elim).
  - Single-elim semifinal losers (same loss round) are marked tied for 3rd.
  - When the final stage only crowns 1st/2nd (championship series of two),
    take the highest non-advancing teams from the stage before the final
    (pool standings, bracket loss depth, etc.).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import (
    Team,
    Tournament,
    TournamentAlmanac,
    TournamentEntry,
    TournamentGroup,
    TournamentStage,
    TournamentGame,
    Game,
)
from backend.serializers import team_name, team_payload
from backend.sim.tournament_engine import (
    _tournament_champion_team,
    _tournament_runner_up_team,
)
from backend.tournament_champions import (
    tournament_champion_entries_by_id,
    tournament_champion_entry,
)
from backend.test_artifacts import is_test_tournament


def _loss_round_by_team(db: Session, stage_id: int) -> dict[int, int]:
    """Map team_id → highest stage round where they lost a finalized game."""
    loss_round: dict[int, int] = {}
    for tournament_game in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage_id)):
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        home_score = game.home_score or 0
        away_score = game.away_score or 0
        if home_score == away_score:
            continue
        loser_id = game.away_team_id if home_score > away_score else game.home_team_id
        round_number = tournament_game.round_number or 0
        loss_round[loser_id] = max(loss_round.get(loser_id, 0), round_number)
    return loss_round


def _stage_team_ids(db: Session, stage: TournamentStage) -> set[int]:
    """Teams that appear on a stage (entries, else game participants)."""
    entry_ids = {
        entry.team_id
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        if entry.team_id is not None
    }
    if entry_ids:
        return entry_ids
    teams: set[int] = set()
    for tournament_game in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)):
        if tournament_game.home_team_id:
            teams.add(tournament_game.home_team_id)
        if tournament_game.away_team_id:
            teams.add(tournament_game.away_team_id)
    return teams


def _places_from_elim_losses(
    db: Session,
    stage: TournamentStage,
    *,
    excluded: set[int],
    start_place: int = 3,
    max_place: int | None = 4,
) -> list[tuple[int, Team, bool]]:
    """
    Rank remaining finishers by how deep they lost in an elimination stage.

    Teams that share the same highest loss round (classic single-elim semis)
    are returned as tied for the current place (tied=True). With the default
    `max_place=4` (top-four mode), the first tied band stops ranking (semis
    occupy 3rd/4th). Pass `max_place=None` for full olympic ranking beyond 4th
    (next place after a tied band of N at P is P+N).
    """
    by_round: dict[int, list[int]] = defaultdict(list)
    for team_id, round_number in _loss_round_by_team(db, stage.id).items():
        if team_id in excluded:
            continue
        by_round[round_number].append(team_id)

    if not by_round:
        return []

    results: list[tuple[int, Team, bool]] = []
    place = start_place
    for round_number in sorted(by_round.keys(), reverse=True):
        if max_place is not None and place > max_place:
            break
        team_ids = sorted(by_round[round_number])
        tied = len(team_ids) > 1
        band: list[tuple[int, Team, bool]] = []
        for team_id in team_ids:
            team = db.get(Team, team_id)
            if team is None:
                continue
            band.append((place, team, tied))
        if not band:
            continue
        results.extend(band)
        if tied:
            if max_place is not None:
                # Top-four mode: semis-style tie occupies this place (+ next); stop.
                break
            place += len(band)
        else:
            place += 1
    return results


def _ordered_pool_non_advancers(
    db: Session,
    stage: TournamentStage,
    *,
    advanced: set[int],
) -> list[tuple[int, int, int, float]]:
    """
    Non-advancers from a pool/group stage, best finish first.

    Returns (standing, -wins, -run_diff, team_id) sort keys already applied
    as ordered team_ids with standing for tie detection.
    """
    from backend.sim.group_tiebreakers import group_standings_snapshot

    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)))
    groups = list(db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)))
    rows: list[tuple[int, int, int, int]] = []
    if groups:
        for group in groups:
            for snap in group_standings_snapshot(db, stage, entries, group_id=group.id):
                team_id = snap["team_id"]
                if team_id in advanced:
                    continue
                rows.append(
                    (
                        int(snap["standing"]),
                        -int(snap["wins"] or 0),
                        -int(snap["run_diff"] or 0),
                        team_id,
                    )
                )
    else:
        # No groups — treat stage entries as one table ordered by seed/status.
        for entry in sorted(entries, key=lambda row: (row.seed is None, row.seed or 10_000, row.team_id)):
            if entry.team_id in advanced:
                continue
            rows.append((entry.seed or 10_000, 0, 0, entry.team_id))

    rows.sort()
    return rows


def _places_from_penultimate_stage(
    db: Session,
    stage: TournamentStage,
    *,
    advanced: set[int],
    excluded: set[int],
    start_place: int = 3,
) -> list[tuple[int, Team, bool]]:
    """Highest non-advancing teams from the stage before the final."""
    fmt = (stage.format or "").lower()
    results: list[tuple[int, Team, bool]] = []

    if fmt in {"pool_play", "round_robin", "swiss", "swiss_pool_race"} or db.scalars(
        select(TournamentGroup.id).where(TournamentGroup.stage_id == stage.id).limit(1)
    ).first():
        ordered = _ordered_pool_non_advancers(db, stage, advanced=advanced | excluded)
        # Group consecutive equal standings as ties when they would fill 3rd/4th.
        place = start_place
        index = 0
        while index < len(ordered) and place <= 4:
            standing = ordered[index][0]
            band = [row for row in ordered[index:] if row[0] == standing]
            tied = len(band) > 1 and place == 3
            # Only consume what we still need (2 slots max for 3rd/4th).
            slots_left = 5 - place
            take = band[: max(slots_left, 2 if tied else 1)]
            for _, _, _, team_id in take:
                if place > 4 and not tied:
                    break
                team = db.get(Team, team_id)
                if team is None:
                    continue
                results.append((start_place if tied else place, team, tied))
            if tied:
                break
            place += len(take)
            index += len(band)
        return results

    # Elimination / other — rank by loss depth among teams that did not advance.
    loss_excluded = advanced | excluded
    return _places_from_elim_losses(db, stage, excluded=loss_excluded, start_place=start_place)


def _edition_stages(db: Session, tournament_id: int) -> list[TournamentStage]:
    """Non-zero stages for an edition, ascending by stage_number."""
    cache = db.info.setdefault("sim545_edition_stages", {})
    cached = cache.get(tournament_id)
    if cached is not None:
        return cached
    stages = [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number.asc())
        )
        if stage.stage_number != 0
    ]
    cache[tournament_id] = stages
    return stages


def _pool_final_stage_ready(db: Session, stage: TournamentStage | None) -> bool:
    """True when a pool/swiss final should drive places from the table (SIM-446)."""
    from backend.tournament_champions import is_pool_like_stage

    if stage is None or not is_pool_like_stage(stage):
        return False
    if stage.status == "complete":
        return True
    tournament = db.get(Tournament, stage.tournament_id) if stage.tournament_id else None
    return tournament is not None and tournament.status in {"complete", "final"}


def _places_from_pool_standings(
    db: Session,
    stage: TournamentStage,
    *,
    max_place: int | None = None,
) -> list[tuple[int, Team, bool]]:
    """
    Dense 1..N places from final-stage pool/swiss standings only.

    Never mixes bracket loss rounds or seed order — seeds can disagree with the
    table (Big XII Conf I: Austria seed 1, Cameroon seed 2 near the bottom).
    Tiebreakers already resolved in ordered_pool_stage_entries, so places are
    unique (tied=False).
    """
    from backend.tournament_champions import ordered_pool_stage_entries

    results: list[tuple[int, Team, bool]] = []
    for place, entry in enumerate(ordered_pool_stage_entries(db, stage), start=1):
        if max_place is not None and place > max_place:
            break
        if entry.team_id is None:
            continue
        team = db.get(Team, entry.team_id)
        if team is None:
            continue
        results.append((place, team, False))
    return results


def tournament_top_four(db: Session, tournament_id: int) -> list[tuple[int, Team, bool]]:
    """
    Return up to four (place, team, tied) finishers for one tournament edition.

    `tied` is True when multiple teams share a place (e.g. single-elim semis
    both finish tied for 3rd).
    """
    stages = _edition_stages(db, tournament_id)
    if stages and _pool_final_stage_ready(db, stages[-1]):
        # Final pool / swiss / Big XII table decides 1–4 directly (SIM-446).
        placed_pool = _places_from_pool_standings(db, stages[-1], max_place=4)
        if placed_pool:
            return placed_pool

    champion = _tournament_champion_team(db, tournament_id)
    if champion is None:
        return []

    placed: list[tuple[int, Team, bool]] = [(1, champion, False)]
    runner_up = _tournament_runner_up_team(db, tournament_id)
    if runner_up is not None and runner_up.id != champion.id:
        placed.append((2, runner_up, False))

    if not stages:
        return placed

    final_stage = stages[-1]
    # Pool-like finals never remix via elim losses — standings path above already ran.
    from backend.tournament_champions import is_pool_like_stage

    if is_pool_like_stage(final_stage):
        return placed

    taken = {team.id for _, team, _ in placed}
    final_teams = _stage_team_ids(db, final_stage)

    # Prefer finishers from the final stage when it has real placement depth
    # (bronze game, multi-elim, 4+ team bracket with semifinal losers).
    final_extras = _places_from_elim_losses(db, final_stage, excluded=taken, start_place=3)
    use_final = bool(final_extras) and (
        len(final_teams) > 2
        or any(tied for _, _, tied in final_extras)
        or len(final_extras) >= 2
    )

    if use_final:
        for place, team, tied in final_extras:
            if team.id in taken:
                continue
            placed.append((place, team, tied))
            taken.add(team.id)
            if len(placed) >= 4:
                break
        return placed

    # Championship-only final (typical: two teams advance) — use prior stage.
    if len(stages) >= 2:
        penultimate = stages[-2]
        extras = _places_from_penultimate_stage(
            db,
            penultimate,
            advanced=final_teams,
            excluded=taken,
            start_place=3,
        )
        for place, team, tied in extras:
            if team.id in taken:
                continue
            placed.append((place, team, tied))
            taken.add(team.id)
            if len(placed) >= 4:
                break

    return placed


def tournament_finishing_places(db: Session, tournament_id: int) -> dict[int, int]:
    """
    Best finishing place per team, including beyond top 4 when bracket depth allows.

    Starts from champion / runner-up / top-four, then continues olympic ranking
    through the rest of the final-stage elimination bracket (8 / 16 / 32 …).
    """
    places: dict[int, int] = {}
    stages = _edition_stages(db, tournament_id)
    if stages and _pool_final_stage_ready(db, stages[-1]):
        # Pool / swiss / Big XII: table only — never elim-loss or seed fallback.
        for place, team, _tied in _places_from_pool_standings(db, stages[-1]):
            if place < 1:
                continue
            current = places.get(team.id)
            places[team.id] = place if current is None else min(current, place)
        return places

    for place, team, _tied in tournament_top_four(db, tournament_id):
        if place < 1:
            continue
        current = places.get(team.id)
        places[team.id] = place if current is None else min(current, place)

    if not stages:
        return places

    final_stage = stages[-1]
    from backend.tournament_champions import is_pool_like_stage

    if is_pool_like_stage(final_stage):
        return places

    champion = _tournament_champion_team(db, tournament_id)
    if champion is None:
        return places

    taken = {champion.id}
    runner_up = _tournament_runner_up_team(db, tournament_id)
    if runner_up is not None and runner_up.id != champion.id:
        taken.add(runner_up.id)

    for place, team, _tied in _places_from_elim_losses(
        db, final_stage, excluded=taken, start_place=3, max_place=None
    ):
        if place < 1:
            continue
        current = places.get(team.id)
        places[team.id] = place if current is None else min(current, place)
    return places


def _final_stage_places(
    db: Session,
    tournament_id: int,
) -> dict[int, tuple[int, bool]]:
    """Final-stage place map for one edition, built once per session (SIM-545)."""
    cache = db.info.setdefault("sim545_final_places", {})
    cached = cache.get(tournament_id)
    if cached is not None:
        return cached

    places: dict[int, tuple[int, bool]] = {}
    stages = _edition_stages(db, tournament_id)
    if stages and _pool_final_stage_ready(db, stages[-1]):
        for place, team, tied in _places_from_pool_standings(db, stages[-1]):
            places[team.id] = (place, tied)
        cache[tournament_id] = places
        return places

    for place, team, tied in tournament_top_four(db, tournament_id):
        places[team.id] = (place, tied)

    champion = _tournament_champion_team(db, tournament_id)
    if champion is None or not stages:
        cache[tournament_id] = places
        return places

    taken = {champion.id}
    runner_up = _tournament_runner_up_team(db, tournament_id)
    if runner_up is not None and runner_up.id != champion.id:
        taken.add(runner_up.id)

    final_stage = stages[-1]
    from backend.tournament_champions import is_pool_like_stage

    if is_pool_like_stage(final_stage):
        cache[tournament_id] = places
        return places

    for place, team, tied in _places_from_elim_losses(
        db, final_stage, excluded=taken, start_place=3, max_place=None
    ):
        places.setdefault(team.id, (place, tied))
    cache[tournament_id] = places
    return places


def _final_stage_place_for_team(
    db: Session,
    tournament_id: int,
    team_id: int,
) -> tuple[int, bool] | None:
    """
    Place (and tie flag) for a team that reached the final stage.

    Pool finals use table standings only; brackets use champion / runner-up /
    loss-depth ranking.
    """
    return _final_stage_places(db, tournament_id).get(team_id)


def _finisher_payload(team: Team, *, place: int, tied: bool = False, championships: int | None = None) -> dict:
    payload = {
        "place": place,
        "tied": tied,
        "team": team_payload(team),
        "team_id": team.id,
        "team_name": team_name(team),
    }
    if championships is not None:
        payload["championships"] = championships
    return payload


def format_place_label(place: int, *, tied: bool = False) -> str:
    """Human-readable finish label: Champion, 2nd, T-3, 4th, T-5th, …"""
    if place <= 0:
        return "Eliminated"
    if place == 1:
        return "Champion"
    if place == 2 and not tied:
        return "2nd"
    if tied and place <= 4:
        # Top-four convention: T-3 / T-4 (no ordinal suffix).
        return f"T-{place}"
    # 11/12/13 stay "th"; otherwise 1/2/3 endings use st/nd/rd.
    if 10 < (place % 100) < 14:
        ordinal = f"{place}th"
    else:
        endings = {1: "st", 2: "nd", 3: "rd"}
        ordinal = f"{place}{endings.get(place % 10, 'th')}"
    return f"T-{ordinal}" if tied else ordinal


def _run_is_finished(
    *,
    tournament: Tournament,
    entry: TournamentEntry,
    stage: TournamentStage,
) -> bool:
    """True when this team's tournament run is over (not still playing)."""
    if entry.status in {"eliminated", "champion", "advanced"}:
        return True
    if tournament.status in {"complete", "final"}:
        return True
    # Stage closed but entry left "active" — common stale state after advancement
    # or cleanup; treat the run as finished so history never sticks on In progress.
    if stage.status == "complete":
        return True
    return False


def _stage_display_name(stage: TournamentStage, *, generic: bool = True) -> str:
    """Display label for a stage.

    SIM-477 UAT: use generic ``Stage N`` labels, never authored names such as
    ``Group Stage`` / ``Euro™ Group Stage``. ``generic=False`` is retained only
    for internal year-code semantics that historically inspected stage names.
    """
    if not generic:
        authored = (stage.name or "").strip()
        if authored:
            return authored
    try:
        return f"Stage {int(stage.stage_number)}"
    except (TypeError, ValueError):
        return "Stage"


def _stage_number_from_text(text: str | None) -> int | None:
    match = re.search(r"\bstage\s+(\d+)\b", text or "", flags=re.IGNORECASE)
    if match is None:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def tournament_team_result_label(
    db: Session,
    *,
    team_id: int,
    tournament: Tournament,
    entry: TournamentEntry,
    stage: TournamentStage,
    generic_stage_labels: bool = True,
) -> str:
    """
    Result string for a team's deepest entry in one tournament edition.

    Rules:
      - Still playing → "In progress"
      - Intermediate stage champion (not overall) → Stage N
      - Reached final stage → Champion / 2nd / T-3 / … via top-four logic
      - Final-stage elim outside top four → "Eliminated — Stage N · {place}"
      - Eliminated before final stage → "Eliminated — Stage N"

    ``generic_stage_labels=False`` preserves authored stage names for internal
    callers (club year-code token semantics); player-facing history uses the
    generic ``Stage N`` form.
    """
    from backend.legacy_ranking import final_stage_for_tournament

    final_stage = final_stage_for_tournament(db, tournament.id)
    reached_final = final_stage is not None and stage.id == final_stage.id
    finished = _run_is_finished(tournament=tournament, entry=entry, stage=stage)
    stage_label = _stage_display_name(stage, generic=generic_stage_labels)

    if entry.status == "champion":
        # Intermediate multi-elim bracket wins are not overall tournament titles.
        if final_stage is not None and entry.stage_id != final_stage.id:
            return stage_label if generic_stage_labels else (stage.name or "Advanced")
        return "Champion"

    if not finished:
        return "In progress"

    if reached_final:
        place_info = _final_stage_place_for_team(db, tournament.id, team_id)
        if place_info is not None:
            place, tied = place_info
            # Top-four finishes stay as bare place labels (Champion / 2nd / T-3 / …).
            if place <= 4:
                return format_place_label(place, tied=tied)
            return f"Eliminated — {stage_label} · {format_place_label(place, tied=tied)}"
        # Final-stage participant with no recoverable place.
        return f"Eliminated — {stage_label}"

    if entry.status == "advanced":
        return stage_label if generic_stage_labels else (stage.name or "Advanced")

    return f"Eliminated — {stage_label}"


def tournament_result_stage_number(
    placement: str,
    *,
    stage_name: str | None = None,
    stage_number: int | None = None,
) -> int | None:
    """Stage number for a result that has no numeric final-stage place.

    Returns ``None`` for in-progress, podium/place-only, or unknown results.
    Accepts the structured stage number first, then parses legacy ``Stage N``
    text from the placement or authored stage name.
    """
    text = (placement or "").strip()
    if text == "In progress":
        return None
    if text in {"Champion", "Runner-up", "Participant", "—"}:
        return None
    # Bare place labels ("2nd", "T-3", "5th") have no stage component.
    if text and " — " not in text and " · " not in text and placement_rank(text) is not None:
        return None
    if stage_number is not None:
        try:
            return int(stage_number)
        except (TypeError, ValueError):
            pass
    return _stage_number_from_text(text) or _stage_number_from_text(stage_name)


def tournament_result_stage_label(
    placement: str,
    *,
    stage_name: str | None = None,
    stage_number: int | None = None,
) -> str | None:
    """Generic ``Stage N`` label for a result with no numeric place.

    Falls back to an authored stage name only when no stage number can be
    recovered (legacy rows). ``In progress`` and podium/place-only results
    return ``None``.
    """
    number = tournament_result_stage_number(
        placement, stage_name=stage_name, stage_number=stage_number
    )
    if number is not None:
        return f"Stage {number}"
    if (placement or "").strip() == "In progress":
        return None
    return (stage_name or "").strip() or None


def placement_rank(placement: str) -> int | None:
    """Numeric rank for sorting best finishes (Champion=1, T-3=3, …)."""
    if not placement:
        return None
    # "Eliminated — Final Bracket · 5th" / "… · T-5" → parse the place suffix.
    if " · " in placement:
        return placement_rank(placement.rsplit(" · ", 1)[-1])
    if placement == "Champion":
        return 1
    if placement in {"Runner-up", "2nd"}:
        return 2
    if placement.startswith("T-"):
        try:
            return int(placement[2:].rstrip("stndrh"))
        except ValueError:
            return None
    # "3rd", "4th", "5th", …
    digits = ""
    for char in placement:
        if char.isdigit():
            digits += char
        else:
            break
    if digits:
        return int(digits)
    return None


def _competition_editions(db: Session, tournament: Tournament) -> list[Tournament]:
    """Editions sharing this competition name (same set as history / timeline)."""
    return [
        edition
        for edition in db.scalars(
            select(Tournament)
            .where(Tournament.name == tournament.name)
            .order_by(Tournament.season.asc(), Tournament.id.asc())
        ).all()
        if not is_test_tournament(edition)
    ]


def build_tournament_history(db: Session, tournament: Tournament) -> list[dict]:
    """Year-by-year history for all editions sharing this tournament's name."""
    editions = _competition_editions(db, tournament)
    if not editions:
        return []

    edition_ids = [edition.id for edition in editions]
    champion_by_tournament = {
        tournament_id: entry.team_id
        for tournament_id, entry in tournament_champion_entries_by_id(db, edition_ids).items()
        if entry.team_id is not None
    }

    # Cumulative title counts through each season (for the winner's (#)).
    title_counts: Counter[int] = Counter()
    winner_titles_by_tournament: dict[int, int] = {}
    for edition in editions:
        winner_id = champion_by_tournament.get(edition.id)
        if winner_id is None:
            continue
        title_counts[winner_id] += 1
        winner_titles_by_tournament[edition.id] = title_counts[winner_id]

    history: list[dict] = []
    for edition in reversed(editions):
        if champion_by_tournament.get(edition.id) is None:
            continue

        finishers = tournament_top_four(db, edition.id)
        top_four = [
            _finisher_payload(
                team,
                place=place,
                tied=tied,
                championships=winner_titles_by_tournament.get(edition.id) if place == 1 else None,
            )
            for place, team, tied in finishers
        ]
        if not top_four:
            continue

        history.append(
            {
                "season": edition.season,
                "tournament_id": edition.id,
                "status": edition.status,
                "is_current": edition.id == tournament.id,
                "champion_championships": winner_titles_by_tournament.get(edition.id),
                "top_four": top_four,
            }
        )
    return history


_CONTINUOUS_OLYMPIC_FORMATS = frozenset({"double_elim", "triple_elim"})


def _final_stage_for_edition(db: Session, tournament_id: int) -> TournamentStage | None:
    stages = [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number.asc())
        )
        if stage.stage_number != 0
    ]
    return stages[-1] if stages else None


def _edition_field_size(db: Session, tournament_id: int) -> int:
    """Entrant / bracket size for allowed-N depth (prefer final stage, else any stage)."""
    stages = [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number.asc())
        )
        if stage.stage_number != 0
    ]
    if not stages:
        return 0
    final_stage = stages[-1]
    for stage in (final_stage, *reversed(stages[:-1])):
        config = stage.config if isinstance(stage.config, dict) else {}
        configured = int(config.get("team_count") or 0)
        if configured > 0:
            return configured
        entry_count = len(_stage_team_ids(db, stage))
        if entry_count > 0:
            return entry_count
    return 0


def _covering_power_of_two(place: int) -> int:
    """Smallest power-of-two band that includes this olympic place (3→4, 5→8)."""
    if place <= 1:
        return 1
    if place <= 2:
        return 2
    depth = 4
    while depth < place:
        depth *= 2
    return depth


def _power_of_two_top_n(max_n: int) -> list[int]:
    if max_n < 1:
        return []
    depths: list[int] = []
    value = 1
    while value <= max_n:
        depths.append(value)
        value *= 2
    return depths


def allowed_tournament_top_n(
    *,
    max_place: int,
    max_field: int,
    formats: set[str],
) -> list[int]:
    """
    Bracket-aware Top N options for the finishes timeline.

    Single-elim (power-of-two bands): 1, 2, 4, 8, … — never arbitrary like 5.
    Continuous olympic depth (double/triple elim): 1 … max.
    """
    ceiling = max(max_place, max_field, 0)
    if ceiling < 1:
        return [1]

    normalized = {(fmt or "").lower() for fmt in formats if fmt}
    # Continuous olympic places when double/triple-elim depth exists across editions.
    # Otherwise treat as power-of-two bracket bands (single-elim / unknown).
    continuous = bool(normalized & _CONTINUOUS_OLYMPIC_FORMATS)

    if continuous:
        return list(range(1, ceiling + 1))

    # Power-of-two bands: cover the deepest observed place (place 5 → need top 8).
    cover = max(_covering_power_of_two(max_place), _covering_power_of_two(max_field) if max_field else 1)
    # Field size itself when it is already a power of two.
    if max_field > 0:
        cover = max(cover, _covering_power_of_two(max_field))
    return _power_of_two_top_n(cover)


def default_tournament_top_n(allowed: list[int], *, preferred: int = 4) -> int:
    if not allowed:
        return preferred
    if preferred in allowed:
        return preferred
    # Prefer the largest option that does not exceed preferred, else smallest available.
    below = [value for value in allowed if value <= preferred]
    return max(below) if below else min(allowed)


def build_tournament_timeline(db: Session, tournament: Tournament) -> dict | None:
    """
    Multi-team finishes timeline across editions sharing this competition name.

    Shape matches league timelines so SeasonTimelineChart can overlay clubs:
    `modes[{ key: finishes, y_metric: placement, series: [...] }]`, plus
    `allowed_top_n` / `default_top_n` for the Top N control.
    """
    from backend.serializers import team_card_payload

    editions = _competition_editions(db, tournament)
    if not editions:
        return {
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "default_mode": "finishes",
            "default_top_n": 4,
            "allowed_top_n": [1, 2, 4],
            "teams": [],
            "modes": [
                {
                    "key": "finishes",
                    "label": "Finishes",
                    "y_label": "Placement",
                    "y_metric": "placement",
                    "higher_is_better": False,
                    "y_min": 1,
                    "y_max": 4,
                    "series": [],
                }
            ],
        }

    edition_ids = [edition.id for edition in editions]
    champion_by_tournament = {
        tournament_id: entry.team_id
        for tournament_id, entry in tournament_champion_entries_by_id(db, edition_ids).items()
        if entry.team_id is not None
    }

    points_by_team: dict[int, list[dict]] = defaultdict(list)
    team_ids: set[int] = set()
    formats: set[str] = set()
    max_place = 0
    max_field = 0

    for edition in editions:
        if champion_by_tournament.get(edition.id) is None:
            continue

        final_stage = _final_stage_for_edition(db, edition.id)
        if final_stage is not None and final_stage.format:
            formats.add(str(final_stage.format).lower())
        max_field = max(max_field, _edition_field_size(db, edition.id))

        places = tournament_finishing_places(db, edition.id)
        if not places:
            continue

        # Tied flags from top-four / full olympic bands for nicer labels.
        # Pool finals: standings only — never borrow elim-loss "T-3" bands
        # (that mislabeled Big XII table teams like Cameroon / Austria).
        tied_by_team: dict[int, bool] = {}
        if final_stage is not None and _pool_final_stage_ready(db, final_stage):
            for place, team, tied in _places_from_pool_standings(db, final_stage):
                tied_by_team[team.id] = tied
        else:
            for place, team, tied in tournament_top_four(db, edition.id):
                tied_by_team[team.id] = tied
            if final_stage is not None:
                taken = {team_id for team_id, place in places.items() if place <= 2}
                for place, team, tied in _places_from_elim_losses(
                    db, final_stage, excluded=taken, start_place=3, max_place=None
                ):
                    tied_by_team.setdefault(team.id, tied)

        for team_id, place in places.items():
            if place < 1:
                continue
            team = db.get(Team, team_id)
            if team is None:
                continue
            team_ids.add(team_id)
            max_place = max(max_place, place)
            tied = bool(tied_by_team.get(team_id, False))
            points_by_team[team_id].append(
                {
                    "season": edition.season,
                    "value": place,
                    "label": format_place_label(place, tied=tied),
                    "tournament_id": edition.id,
                    "place": place,
                    "tied": tied,
                    "team_id": team_id,
                }
            )

    if max_place < 1 and max_field < 1:
        # No completed editions yet — keep a usable Top N shell (default 4).
        allowed = [1, 2, 4]
        default_n = 4
    else:
        allowed = allowed_tournament_top_n(max_place=max_place, max_field=max_field, formats=formats)
        default_n = default_tournament_top_n(allowed, preferred=4)
    y_max = max(allowed) if allowed else default_n

    teams = list(
        db.scalars(select(Team).where(Team.id.in_(team_ids)).order_by(Team.name.asc(), Team.id.asc())).all()
    ) if team_ids else []
    team_cards = [team_card_payload(team) for team in teams]
    team_by_id = {card["id"]: card for card in team_cards}

    series: list[dict] = []
    for team_id in sorted(
        team_ids,
        key=lambda tid: ((team_by_id.get(tid) or {}).get("name") or "", tid),
    ):
        points = sorted(points_by_team.get(team_id) or [], key=lambda row: row["season"])
        if not points:
            continue
        series.append(
            {
                "team_id": team_id,
                "team": team_by_id.get(team_id),
                "points": points,
            }
        )

    return {
        "tournament_id": tournament.id,
        "tournament_name": tournament.name,
        "default_mode": "finishes",
        "default_top_n": default_n,
        "allowed_top_n": allowed,
        "teams": team_cards,
        "modes": [
            {
                "key": "finishes",
                "label": "Finishes",
                "y_label": "Placement",
                "y_metric": "placement",
                "higher_is_better": False,
                "y_min": 1,
                "y_max": y_max,
                "series": series,
            }
        ],
    }


_COMPLETED_TOURNAMENT_STATUSES = frozenset({"complete", "final"})


def _tournament_is_in_progress(tournament: Tournament, *, has_champion: bool) -> bool:
    if has_champion or tournament.status in _COMPLETED_TOURNAMENT_STATUSES:
        return False
    return tournament.status == "in_progress"


def _team_finisher_payload(team: Team | None) -> dict | None:
    if team is None:
        return None
    return {
        **team_payload(team),
        "team_id": team.id,
        "team_name": team_name(team),
    }


def build_season_tournament_archive(db: Session, season: int) -> list[dict]:
    """
    Year-scoped tournament rows for the History archive page.

    Includes completed editions (champion or terminal status) and in-progress
    editions for the live year without fabricated champions.
    """
    editions = [
        edition
        for edition in db.scalars(
            select(Tournament)
            .where(Tournament.season == season)
            .order_by(Tournament.name.asc(), Tournament.id.asc())
        ).all()
        if not is_test_tournament(edition)
    ]
    if not editions:
        return []

    edition_ids = [edition.id for edition in editions]
    champion_by_tournament = tournament_champion_entries_by_id(db, edition_ids)
    almanac_ids = {
        row
        for row in db.scalars(
            select(TournamentAlmanac.tournament_id).where(TournamentAlmanac.tournament_id.in_(edition_ids))
        ).all()
    }

    archive: list[dict] = []
    for edition in editions:
        champion_entry = champion_by_tournament.get(edition.id) or tournament_champion_entry(db, edition.id)
        has_champion = champion_entry is not None and champion_entry.team_id is not None
        in_progress = _tournament_is_in_progress(edition, has_champion=has_champion)
        is_complete = has_champion or edition.status in _COMPLETED_TOURNAMENT_STATUSES
        if not is_complete and not in_progress:
            continue

        champion_team = db.get(Team, champion_entry.team_id) if has_champion else None
        runner_up_team = _tournament_runner_up_team(db, edition.id) if has_champion else None

        row: dict = {
            "tournament_id": edition.id,
            "name": edition.name,
            "abbreviation": edition.abbreviation,
            "type": edition.type,
            "status": edition.status,
            "in_progress": in_progress,
            "champion": _team_finisher_payload(champion_team),
            "runner_up": _team_finisher_payload(runner_up_team),
            "almanac_path": f"/almanac/tournament/{edition.id}" if edition.id in almanac_ids else None,
        }
        archive.append(row)
    return archive
