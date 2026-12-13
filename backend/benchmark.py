"""
FILE GUIDE — simulation performance benchmarks
==============================================
What this file does:
    Times how long key simulation operations take and counts SQL statements:
    one game, one league day, midseason, end of season, a full season, postseason,
    and offseason-to-new-year on disposable worlds (SIM-41 / SIM-548). Always
    uses a temporary .sim — never the player's active save. Optional live-save
    reports copy the file first and never mutate the original.

Who calls it:
    Run directly as a script (`python -m backend.benchmark`) or from dev tooling.
    Not used during normal gameplay.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from time import perf_counter

from backend.config import get_settings
from backend.creation import create_league_from_payload
from backend.database import SessionLocal, get_active_db_path, init_db, rebind_engine
from backend.models import CurrentSeasonState, Game, Player, PlayerSkills, Team
from backend.perf import collect_runtime_metadata, count_queries
from backend.seed import reset_database
from backend.sim.calendar import (
    MAX_ADVANCE_STEPS,
    advance_next_event,
    advance_to_season_milestone,
    confirm_offseason,
    is_offseason_confirm_checkpoint,
    offseason_needs_confirm,
    simulate_full_season,
    simulate_next_day,
)
from backend.sim.commit import commit_simulation
from backend.sim.engine import simulate_game


def _team_payload(name: str, abbr: str, country: str) -> dict:
    return {
        "name": name,
        "nick_name": name,
        "abbreviation": abbr,
        "country": country,
        "subleague": "Main",
        "division": "Main",
    }


def _league_payload(*, name: str, abbr: str, teams: list[dict], total_games: int) -> dict:
    return {
        "name": name,
        "abbreviation": abbr,
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": total_games},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": teams,
        "playoff": {"enabled": True, "mode": "top_n", "top_n": 4, "series_length": 1},
    }


def live_save_path() -> Path:
    """Canonical player save that benches must never bind or mutate."""
    return (Path(get_settings().saves_dir) / "abc.sim").resolve()


def fingerprint_save(path: Path) -> dict[str, int | str | None]:
    """Size + mtime + short hash so a report can prove the live save was untouched."""
    resolved = Path(path)
    if not resolved.is_file():
        return {"path": str(resolved), "exists": 0, "size": None, "mtime_ns": None, "sha256_16": None}
    digest = hashlib.sha256()
    with resolved.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = resolved.stat()
    return {
        "path": str(resolved),
        "exists": 1,
        "size": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
        "sha256_16": digest.hexdigest()[:16],
    }


def _assert_disposable_path(path: Path) -> None:
    resolved = Path(path).resolve()
    live = live_save_path()
    if resolved == live:
        raise RuntimeError("Benchmarks must not bind or mutate saves/abc.sim")
    saves_dir = Path(get_settings().saves_dir).resolve()
    try:
        resolved.relative_to(saves_dir)
    except ValueError:
        return
    raise RuntimeError(f"Benchmarks must not write inside the saves directory: {resolved}")


def copy_save_for_benchmark(source: Path) -> Path:
    """Copy a live .sim (and WAL sidecars) into a disposable temp path."""
    source = Path(source).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Save to copy was not found: {source}")
    dest_dir = Path(tempfile.mkdtemp(prefix="ootp-bench-copy-"))
    dest = dest_dir / source.name
    shutil.copy2(source, dest)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(source) + suffix)
        if sidecar.exists():
            shutil.copy2(sidecar, Path(str(dest) + suffix))
    _assert_disposable_path(dest)
    return dest


def _seed_six_plus_eight_world(db, *, total_games: int = 30) -> None:
    """Build a 6-team + 8-team club world with short schedules for speed benches."""
    create_league_from_payload(
        db,
        _league_payload(
            name="Six Team League",
            abbr="S6L",
            total_games=total_games,
            teams=[
                _team_payload("Alpha", "ALF", "France"),
                _team_payload("Bravo", "BRA", "Germany"),
                _team_payload("Charlie", "CHA", "Italy"),
                _team_payload("Delta", "DEL", "Spain"),
                _team_payload("Echo", "ECH", "Portugal"),
                _team_payload("Foxtrot", "FOX", "Netherlands"),
            ],
        ),
    )
    create_league_from_payload(
        db,
        _league_payload(
            name="Eight Team League",
            abbr="E8L",
            total_games=total_games,
            teams=[
                _team_payload("Golf", "GLF", "Belgium"),
                _team_payload("Hotel", "HTL", "Austria"),
                _team_payload("India", "IND", "Poland"),
                _team_payload("Juliet", "JUL", "Czechia"),
                _team_payload("Kilo", "KIL", "Sweden"),
                _team_payload("Lima", "LIM", "Norway"),
                _team_payload("Mike", "MIK", "Denmark"),
                _team_payload("November", "NOV", "Ireland"),
            ],
        ),
    )


def _seed_four_eight_world(db, *, total_games: int = 20) -> None:
    """Four 8-team leagues (16 games/day) — the SIM-334 fat-day / huge-scale shape."""
    countries = ("France", "Germany", "Italy", "Spain")
    for league_index, country in enumerate(countries):
        create_league_from_payload(
            db,
            _league_payload(
                name=f"Scale League {league_index + 1}",
                abbr=f"SL{league_index}",
                total_games=total_games,
                teams=[
                    _team_payload(
                        f"Club{league_index}{team_index}",
                        f"L{league_index}{team_index}",
                        country,
                    )
                    for team_index in range(8)
                ],
            ),
        )


def _advance_four_leagues_to_phase(db) -> None:
    """Drive the 4×8 world into league phase without touching the live save."""
    _seed_four_eight_world(db)
    db.flush()
    for _ in range(5000):
        state = db.get(CurrentSeasonState, 1)
        if state is None:
            return
        if state.current_phase == "league":
            return
        scheduled = (
            db.query(Game)
            .filter(Game.status == "scheduled", Game.game_type == "regular")
            .count()
        )
        if scheduled > 0:
            state.current_phase = "league"
            state.phase_day = 0
            db.flush()
            return
        advance_next_event(db, bulk=True)
        db.flush()
    commit_simulation(db)


def _advance_to_league_phase(db, *, total_games: int = 30) -> None:
    """Drive into league phase; create 6+8 clubs when the seed world has none."""
    _seed_six_plus_eight_world(db, total_games=total_games)
    db.flush()
    for _ in range(5000):
        state = db.get(CurrentSeasonState, 1)
        if state is None:
            return
        if state.current_phase == "league":
            return
        scheduled = (
            db.query(Game)
            .filter(Game.status == "scheduled", Game.game_type == "regular")
            .count()
        )
        if scheduled > 0:
            state.current_phase = "league"
            state.phase_day = 0
            db.flush()
            return
        advance_next_event(db, bulk=True)
        db.flush()
    commit_simulation(db)


def _bind_temp_bench_db() -> Path:
    """Point the engine at a disposable .sim so real saves are never touched."""
    fd, name = tempfile.mkstemp(prefix="ootp-bench-", suffix=".sim")
    import os

    os.close(fd)
    path = Path(name)
    path.unlink(missing_ok=True)
    _assert_disposable_path(path)
    rebind_engine(path)
    init_db()
    reset_database()
    return path


def _measure(label: str, action, *, prepare=None) -> dict[str, float | int]:
    """Run ``action(db)`` on a freshly seeded temp DB and return timing + statement count."""
    bench_path = _bind_temp_bench_db()
    db = SessionLocal()
    try:
        if prepare is not None:
            prepare(db)
            db.commit()
        from backend import database as database_mod

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            action(db)
            db.commit()
            elapsed_ms = round((perf_counter() - start) * 1000, 2)
        return {
            f"{label}_ms": elapsed_ms,
            f"{label}_statements": counter.statements,
        }
    finally:
        db.close()
        try:
            bench_path.unlink(missing_ok=True)
        except OSError:
            pass


def _phase_token(state: CurrentSeasonState | None) -> str:
    if state is None:
        return ""
    return str(state.current_phase or "")


def _in_postseason(state: CurrentSeasonState | None) -> bool:
    phase = _phase_token(state)
    return phase in {"postseason_i", "postseason_ii", "playoffs", "gac"}


def _drive_calendar(db, *, until, max_steps: int = MAX_ADVANCE_STEPS, confirm_offseason_pauses: bool = False) -> int:
    """Bulk-advance until ``until(db, state)`` is true. Optionally apply offseason confirm."""
    steps = 0
    for _ in range(max_steps):
        state = db.get(CurrentSeasonState, 1)
        if until(db, state):
            return steps
        if confirm_offseason_pauses and offseason_needs_confirm(state):
            confirm_offseason(db)
            db.flush()
            steps += 1
            continue
        payload = advance_next_event(db, bulk=True)
        db.flush()
        steps += 1
        if confirm_offseason_pauses and is_offseason_confirm_checkpoint(payload):
            confirm_offseason(db)
            db.flush()
    state = db.get(CurrentSeasonState, 1)
    if until(db, state):
        return steps
    raise RuntimeError(
        f"Calendar did not reach the bench target in {max_steps} steps "
        f"(phase={_phase_token(state)}, season={getattr(state, 'season', None)})."
    )


def _prepare_postseason(db, *, total_games: int = 30) -> None:
    """Finish the 6+8 regular season so the next event is a postseason stage."""
    _advance_to_league_phase(db, total_games=total_games)
    simulate_full_season(db)
    db.flush()
    _drive_calendar(
        db,
        until=lambda _db, state: _in_postseason(state),
        confirm_offseason_pauses=False,
    )


def _prepare_offseason_confirm(db, *, total_games: int = 30, played_season: bool = True) -> None:
    """Reach an unconfirmed offseason. ``played_season`` runs league + postseason first."""
    if played_season:
        _prepare_postseason(db, total_games=total_games)
        _drive_calendar(
            db,
            until=lambda _db, state: offseason_needs_confirm(state),
            confirm_offseason_pauses=False,
        )
        return
    state = db.get(CurrentSeasonState, 1)
    if not offseason_needs_confirm(state):
        _drive_calendar(
            db,
            until=lambda _db, state: offseason_needs_confirm(state),
            confirm_offseason_pauses=False,
        )


def _run_postseason_event(db) -> None:
    state = db.get(CurrentSeasonState, 1)
    if not _in_postseason(state):
        raise RuntimeError(f"Postseason bench started in phase {_phase_token(state)!r}")
    advance_next_event(db, bulk=True)


def _run_offseason_to_new_year(db, *, quick: bool = False) -> None:
    """Confirm offseason, then enter the new year's league calendar."""
    state = db.get(CurrentSeasonState, 1)
    if not offseason_needs_confirm(state):
        raise RuntimeError(
            f"Offseason bench expected an unconfirmed offseason, got phase={_phase_token(state)!r}"
        )
    confirm_offseason(db)
    db.flush()
    if quick:
        advance_next_event(db, bulk=True)
        return
    _drive_calendar(
        db,
        until=lambda _db, current: _phase_token(current) == "league",
        confirm_offseason_pauses=False,
    )


def _ensure_game_rosters(db, game: Game) -> None:
    """Fill empty club rosters before the hydrate probe (untimed prepare)."""
    from backend.roster_fill import ensure_roster_for_lineup

    season = int(game.season)
    for team_id in (game.home_team_id, game.away_team_id):
        team = db.get(Team, team_id)
        if team is not None:
            ensure_roster_for_lineup(db, team, season)


def _hydrate_game_orm(db, game: Game) -> int:
    """Load the roster/skills slice the engine needs for one game."""
    from backend.roster_utils import active_players_for_team

    home = db.get(Team, game.home_team_id)
    away = db.get(Team, game.away_team_id)
    players = []
    if home is not None:
        players.extend(active_players_for_team(db, home))
    if away is not None:
        players.extend(active_players_for_team(db, away))
    player_ids = [player.id for player in players]
    if player_ids:
        db.query(PlayerSkills).filter(PlayerSkills.player_id.in_(player_ids)).all()
    return len(players)


def _measure_cost_splits(*, total_games: int = 30) -> dict[str, float | int]:
    """Separate engine CPU, ORM hydration, SQLite commit, snapshot, and worker costs."""
    from backend import database as database_mod
    from backend.sim.parallel_day import (
        _release_snapshot_files,
        _snapshot_via_vacuum,
        shutdown_day_worker_pool,
    )

    previous = get_active_db_path()
    bench_path = _bind_temp_bench_db()
    db = SessionLocal()
    out: dict[str, float | int] = {}
    try:
        _advance_to_league_phase(db, total_games=total_games)
        db.commit()
        games = (
            db.query(Game)
            .filter(Game.status == "scheduled", Game.game_type == "regular")
            .order_by(Game.date, Game.id)
            .limit(2)
            .all()
        )
        if not games:
            raise RuntimeError("Cost-split bench found no scheduled regular games.")
        first = games[0]
        _ensure_game_rosters(db, first)
        db.flush()

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            hydrated = _hydrate_game_orm(db, first)
            out["orm_hydrate_ms"] = round((perf_counter() - start) * 1000, 2)
            out["orm_hydrate_statements"] = counter.statements
        out["orm_hydrate_players"] = int(hydrated)

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_game(db, first.id, write_logs=False, flush=False, persist=False)
            out["engine_cpu_ms"] = round((perf_counter() - start) * 1000, 2)
            out["engine_cpu_statements"] = counter.statements

        persist_game = games[1] if len(games) > 1 else first
        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_game(db, persist_game.id, write_logs=False, flush=True, persist=True)
            out["orm_persist_game_ms"] = round((perf_counter() - start) * 1000, 2)
            out["orm_persist_game_statements"] = counter.statements

        simulate_next_day(db, bulk=True)
        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            db.commit()
            out["sqlite_commit_ms"] = round((perf_counter() - start) * 1000, 2)
            out["sqlite_commit_statements"] = counter.statements

        start = perf_counter()
        snapshot = _snapshot_via_vacuum(db)
        out["cost_snapshot_ms"] = round((perf_counter() - start) * 1000, 2)
        start = perf_counter()
        _release_snapshot_files(snapshot)
        out["cost_snapshot_release_ms"] = round((perf_counter() - start) * 1000, 2)

        db.close()
        try:
            bench_path.unlink(missing_ok=True)
        except OSError:
            pass
        bench_path = _bind_temp_bench_db()
        db = SessionLocal()
        _advance_four_leagues_to_phase(db)
        db.commit()
        shutdown_day_worker_pool(wait=True)
        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_next_day(db, bulk=True)
            db.commit()
            out["worker_cold_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)
            out["worker_cold_fat_day_statements"] = counter.statements
        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_next_day(db, bulk=True)
            db.commit()
            out["worker_warm_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)
            out["worker_warm_fat_day_statements"] = counter.statements
        print(
            "SIM-548 cost splits "
            f"engine_cpu_ms={out['engine_cpu_ms']} "
            f"orm_hydrate_ms={out['orm_hydrate_ms']} "
            f"orm_persist_game_ms={out['orm_persist_game_ms']} "
            f"sqlite_commit_ms={out['sqlite_commit_ms']} "
            f"cost_snapshot_ms={out['cost_snapshot_ms']} "
            f"worker_cold_fat_day_ms={out['worker_cold_fat_day_ms']} "
            f"worker_warm_fat_day_ms={out['worker_warm_fat_day_ms']}"
        )
        return out
    finally:
        db.close()
        try:
            bench_path.unlink(missing_ok=True)
        except OSError:
            pass
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)


def _measure_live_copy_offseason(source: Path, *, quick: bool = False) -> dict[str, float | int | str]:
    """Time offseason confirm on a copy of a live-shaped save. Never binds the original."""
    from backend import database as database_mod

    source = Path(source).resolve()
    before = fingerprint_save(source)
    copy_path = copy_save_for_benchmark(source)
    previous = get_active_db_path()
    out: dict[str, float | int | str] = {
        "live_copy_source": str(source),
        "live_copy_path": str(copy_path),
        "live_copy_source_sha256_16": str(before.get("sha256_16") or ""),
        "live_copy_source_size": int(before.get("size") or 0),
    }
    db = None
    try:
        rebind_engine(copy_path)
        init_db()
        db = SessionLocal()
        state = db.get(CurrentSeasonState, 1)
        out["live_copy_season"] = int(state.season) if state is not None else 0
        out["live_copy_phase"] = _phase_token(state)
        if state is None:
            raise RuntimeError("Copied save has no CurrentSeasonState row.")
        if not offseason_needs_confirm(state):
            _drive_calendar(
                db,
                until=lambda _db, current: offseason_needs_confirm(current),
                confirm_offseason_pauses=False,
            )
            db.commit()
            state = db.get(CurrentSeasonState, 1)
            out["live_copy_phase_at_confirm"] = _phase_token(state)
        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            _run_offseason_to_new_year(db, quick=quick)
            db.commit()
            out["live_copy_offseason_to_new_year_ms"] = round((perf_counter() - start) * 1000, 2)
            out["live_copy_offseason_to_new_year_statements"] = counter.statements
        after = fingerprint_save(source)
        if after.get("sha256_16") != before.get("sha256_16") or after.get("size") != before.get("size"):
            raise RuntimeError("Live save fingerprint changed during the copy-path bench.")
        print(
            "SIM-548 live-copy offseason "
            f"phase={out.get('live_copy_phase')} "
            f"ms={out['live_copy_offseason_to_new_year_ms']} "
            f"statements={out['live_copy_offseason_to_new_year_statements']}"
        )
        return out
    finally:
        if db is not None:
            db.close()
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)
        try:
            shutil.rmtree(copy_path.parent, ignore_errors=True)
        except OSError:
            pass


# SIM-333 acceptance band for one generated DH league on a 162-game schedule.
# Kept off the default speed suite (that suite is the 30-game SIM-41 world).
LEAGUE_LINES_PRESET = "league_lines"
LEAGUE_LINE_BANDS: dict[str, tuple[float, float]] = {
    "R/G": (4.1, 5.0),
    "BA": (0.240, 0.260),
    "OBP": (0.305, 0.330),
    "SLG": (0.390, 0.430),
    "HR/9": (0.95, 1.40),
    "K%": (0.20, 0.25),
    "BB%": (0.075, 0.100),
    "ERA": (3.90, 4.70),
}


def _calibration_league_payload(*, total_games: int) -> dict:
    """DH league in real seeded parks. Talent comes from the normal region draw."""
    teams = [
        ("New York", "USA", "NYK", "New York"),
        ("Chicago", "USA", "CHI", "Chicago"),
        ("Los Angeles", "USA", "LAD", "Los Angeles"),
        ("Seattle", "USA", "SEA", "Seattle"),
        ("Washington", "USA", "WAS", "Washington"),
        ("Austin", "USA", "AUS", "Austin"),
    ]
    return _league_payload(
        name="Calibration League",
        abbr="CAL",
        total_games=total_games,
        teams=[
            {
                **_team_payload(name, abbr, country),
                "city": city,
            }
            for name, country, abbr, city in teams
        ],
    ) | {"region": "Anglo America", "pitchers_hit": False, "uses_dh": True}


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    idx = (len(ordered) - 1) * pct
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def print_league_lines(db) -> dict[str, float]:
    """Print league totals from counting stats and game scores next to the SIM-333 band."""
    from collections import defaultdict

    from backend.models import Game, League, Player, PlayerSeasonStats, Team

    league = db.query(League).filter(League.abbreviation == "CAL").one()
    teams = db.query(Team).filter(Team.league_id == league.id).all()
    team_ids = [team.id for team in teams]
    team_names = {team.id: team.abbreviation for team in teams}
    games = (
        db.query(Game)
        .filter(
            Game.league_id == league.id,
            Game.game_type == "regular",
            Game.status == "final",
        )
        .all()
    )
    runs = sum(int(game.home_score or 0) + int(game.away_score or 0) for game in games)
    team_games = len(games) * 2
    rpg = runs / team_games if team_games else 0.0

    rows = (
        db.query(PlayerSeasonStats, Player)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .filter(PlayerSeasonStats.team_id.in_(team_ids))
        .all()
    )
    bat = defaultdict(int)
    by_team: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    ops_values: list[float] = []
    pit_start = defaultdict(float)
    pit_relief = defaultdict(float)
    for stats, player in rows:
        pa = int(stats.pa or 0)
        ab = int(stats.ab or 0)
        if pa > 0 or ab > 0:
            for key in ("pa", "ab", "hits", "doubles", "triples", "hr", "bb", "so", "hbp", "sf"):
                bat[key] += int(getattr(stats, key) or 0)
            by_team[int(stats.team_id)][0] += int(stats.hits or 0)
            by_team[int(stats.team_id)][1] += ab
        ip = float(stats.ip or 0)
        if ip > 0 and player.position in {"SP", "RP", "CL"}:
            bucket = pit_start if int(stats.gs or 0) > 0 else pit_relief
            bucket["ip"] += ip
            bucket["er"] += int(stats.er or 0)
            bucket["h"] += int(stats.h or 0)
            bucket["bb"] += int(stats.bb or 0)
            bucket["so"] += int(stats.so or 0)
            bucket["hr"] += int(stats.hr_allowed or 0)
            bucket["r"] += int(stats.runs_allowed or 0)

    ab = bat["ab"]
    pa = bat["pa"] or (ab + bat["bb"] + bat["hbp"] + bat["sf"])
    singles = bat["hits"] - bat["doubles"] - bat["triples"] - bat["hr"]
    tb = singles + 2 * bat["doubles"] + 3 * bat["triples"] + 4 * bat["hr"]
    ba = bat["hits"] / ab if ab else 0.0
    obp_den = ab + bat["bb"] + bat["hbp"] + bat["sf"]
    obp = (bat["hits"] + bat["bb"] + bat["hbp"]) / obp_den if obp_den else 0.0
    slg = tb / ab if ab else 0.0
    k_pct = bat["so"] / pa if pa else 0.0
    bb_pct = bat["bb"] / pa if pa else 0.0

    ip = pit_start["ip"] + pit_relief["ip"]
    er = pit_start["er"] + pit_relief["er"]
    era = (er * 9 / ip) if ip else 0.0
    whip = ((pit_start["h"] + pit_relief["h"] + pit_start["bb"] + pit_relief["bb"]) / ip) if ip else 0.0
    hr9 = ((pit_start["hr"] + pit_relief["hr"]) * 9 / ip) if ip else 0.0
    double_per_triple = (bat["doubles"] / bat["triples"]) if bat["triples"] else float("inf")

    # Part-time regulars count; cup-of-coffee lines do not.
    pa_floor = max(50, int(0.5 * (team_games / max(len(teams), 1))))
    for stats, player in rows:
        if player.position in {"SP", "RP", "CL"}:
            continue
        if int(stats.pa or 0) < pa_floor or int(stats.ab or 0) <= 0:
            continue
        hbp = int(stats.hbp or 0)
        sf = int(stats.sf or 0)
        hits = int(stats.hits or 0)
        walks = int(stats.bb or 0)
        at_bats = int(stats.ab or 0)
        player_singles = hits - int(stats.doubles or 0) - int(stats.triples or 0) - int(stats.hr or 0)
        player_tb = (
            player_singles
            + 2 * int(stats.doubles or 0)
            + 3 * int(stats.triples or 0)
            + 4 * int(stats.hr or 0)
        )
        den = at_bats + walks + hbp + sf
        player_obp = (hits + walks + hbp) / den if den else 0.0
        player_slg = player_tb / at_bats
        ops_values.append(player_obp + player_slg)

    p10 = _percentile(ops_values, 0.10)
    p90 = _percentile(ops_values, 0.90)
    team_bas = []
    for team_id, (hits, at_bats) in by_team.items():
        team_ba = hits / at_bats if at_bats else 0.0
        team_bas.append((team_names.get(team_id, str(team_id)), team_ba))

    measured = {
        "R/G": rpg,
        "BA": ba,
        "OBP": obp,
        "SLG": slg,
        "HR/9": hr9,
        "K%": k_pct,
        "BB%": bb_pct,
        "ERA": era,
    }
    print(f"SIM-333 league lines  games={len(games)} team_games={team_games} pa_floor={pa_floor}")
    for label, (low, high) in LEAGUE_LINE_BANDS.items():
        value = measured[label]
        if label in {"BA", "OBP", "SLG", "K%", "BB%"}:
            shown = f"{value:.3f}"
            band = f"{low:.3f}-{high:.3f}"
        else:
            shown = f"{value:.2f}"
            band = f"{low:.2f}-{high:.2f}"
        flag = "IN" if low <= value <= high else "OUT"
        print(f"  {label:<6} {shown}  band {band}  {flag}")
    print(
        f"  WHIP {whip:.2f} (diagnostic 1.20–1.40)  "
        f"2B/3B {double_per_triple:.1f} (diagnostic about 8–15)  "
        f"2B {bat['doubles']} 3B {bat['triples']} HR {bat['hr']}"
    )

    def _role(label: str, bucket: dict[str, float]) -> None:
        role_ip = bucket["ip"]
        if role_ip <= 0:
            print(f"  {label}: no innings")
            return
        tbf = 3 * role_ip + bucket["h"] + bucket["bb"]
        role_k = bucket["so"] / tbf if tbf else 0.0
        role_hr9 = bucket["hr"] * 9 / role_ip
        print(f"  {label}: K% {role_k * 100:.1f}  HR/9 {role_hr9:.2f}  IP {role_ip:.1f}")

    _role("starters (GS>0)", pit_start)
    _role("relievers (GS=0)", pit_relief)
    if team_bas:
        worst = max(team_bas, key=lambda item: item[1])
        print(f"  highest team BA {worst[0]} {worst[1]:.3f}")
    print(
        f"  OPS spread n={len(ops_values)}  p10 {p10:.3f}  p90 {p90:.3f}  "
        f"gap {p90 - p10:.3f} (need >= 0.150)"
    )
    measured["WHIP"] = whip
    measured["2B/3B"] = double_per_triple
    measured["ops_gap"] = p90 - p10
    measured["max_team_ba"] = max((item[1] for item in team_bas), default=0.0)
    return measured


def run_league_lines(*, total_games: int = 162) -> dict[str, float]:
    """
    Simulate one generated DH league on a total_games schedule and print the band.

    Uses a temporary .sim. Does not run as part of the default speed suite.
    """
    from backend.models import Game, League

    previous = get_active_db_path()
    bench_path = _bind_temp_bench_db()
    db = SessionLocal()
    try:
        payload = _calibration_league_payload(total_games=total_games)
        create_league_from_payload(db, payload)
        # The temp world also has seeded leagues. Only this preset's league is the sample.
        cal = db.query(League).filter(League.abbreviation == "CAL").one()
        db.query(Game).filter(
            Game.game_type == "regular",
            Game.status == "scheduled",
            Game.league_id != cal.id,
        ).delete(synchronize_session=False)
        state = db.get(CurrentSeasonState, 1)
        if state is not None:
            state.current_phase = "league"
            state.phase_day = 0
        # Same talent draw every time this preset runs, still via scaled_skill_draw.
        import random

        from backend.models import Team
        from backend.roster_fill import fill_club_roster_gaps

        roster_rng = random.Random(333)
        season = int(state.season) if state is not None else 2000
        for team in db.query(Team).filter(Team.league_id == cal.id).all():
            fill_club_roster_gaps(db, team, season, rng=roster_rng)
        db.commit()
        simulate_full_season(db, random.Random(333))
        db.commit()
        return print_league_lines(db)
    finally:
        db.close()
        try:
            bench_path.unlink(missing_ok=True)
        except OSError:
            pass
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)


def run_benchmarks(
    *,
    presets: list[str] | None = None,
    quick: bool = False,
    copy_save: Path | None = None,
) -> dict[str, float | int | str]:
    """Run selected timing benchmarks and print/return results."""
    raw = presets or ["all"]
    wanted = {p.replace("-", "_") for p in raw}
    run_all = "all" in wanted
    run_baseline = "baseline" in wanted or "sim548" in wanted or "gate" in wanted
    results: dict[str, float | int | str] = {}
    total_games = 8 if quick else 30
    live_before = fingerprint_save(live_save_path())
    previous = get_active_db_path()

    if run_baseline or copy_save is not None:
        from backend import database as database_mod

        metadata_path = _bind_temp_bench_db()
        try:
            results["runtime"] = collect_runtime_metadata(database_mod.engine)
            print("SIM-548 runtime", results["runtime"])
        finally:
            try:
                metadata_path.unlink(missing_ok=True)
            except OSError:
                pass
            if previous is not None:
                rebind_engine(previous)
            else:
                rebind_engine(memory=True)

    # SIM-333 league lines stay off the default speed suite ("all" and the 30-game labels).
    if LEAGUE_LINES_PRESET in wanted:
        results.update({key: value for key, value in run_league_lines().items() if isinstance(value, (int, float))})

    def one_game(db) -> None:
        scheduled_game = db.query(Game).filter(Game.status == "scheduled", Game.game_type == "regular").first()
        if scheduled_game is None:
            scheduled_game = db.query(Game).filter(Game.status == "scheduled").first()
        simulate_game(db, scheduled_game.id)

    suite = [
        ("single_game", one_game),
        ("next_day", lambda db: simulate_next_day(db, bulk=True)),
        ("midseason", lambda db: advance_to_season_milestone(db, "midseason")),
        ("end_season", lambda db: advance_to_season_milestone(db, "end_season")),
        ("full_season", lambda db: simulate_full_season(db)),
    ]

    try:
        for label, action in suite:
            if not run_all and not run_baseline and label not in wanted:
                continue
            measured = _measure(
                label,
                action,
                prepare=lambda db, games=total_games: _advance_to_league_phase(db, total_games=games),
            )
            results.update(measured)
            print(f"SIM-548 {label} {measured}")
        if run_baseline or "postseason" in wanted:
            measured = _measure(
                "postseason",
                _run_postseason_event,
                prepare=lambda db, games=total_games: _prepare_postseason(db, total_games=games),
            )
            results.update(measured)
            print(f"SIM-548 postseason {measured}")
        if run_baseline or "offseason_to_new_year" in wanted or "offseason" in wanted:
            measured = _measure(
                "offseason_to_new_year",
                lambda db, is_quick=quick: _run_offseason_to_new_year(db, quick=is_quick),
                prepare=lambda db, games=total_games: _prepare_offseason_confirm(
                    db, total_games=games, played_season=True
                ),
            )
            results.update(measured)
            print(f"SIM-548 offseason_to_new_year {measured}")
    finally:
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)

    if (run_all or run_baseline) and results.get("full_season_statements", 0) < 10:
        raise RuntimeError(
            f"full_season benchmark looks empty ({results.get('full_season_statements')} statements); "
            "world may not have reached league phase."
        )

    if "full_season_ms" in results:
        print(
            f"SIM-298 rest-of-season wall_ms={results['full_season_ms']} "
            f"statements={results.get('full_season_statements')}"
        )

    if run_baseline or "leftovers" in wanted or "sim334" in wanted:
        results.update(_measure_sim334_leftovers())

    if run_baseline or "cost_splits" in wanted:
        results.update(_measure_cost_splits(total_games=total_games))

    if copy_save is not None:
        results.update(_measure_live_copy_offseason(Path(copy_save), quick=quick))

    live_after = fingerprint_save(live_save_path())
    results["live_save_unchanged"] = int(
        live_before.get("sha256_16") == live_after.get("sha256_16")
        and live_before.get("size") == live_after.get("size")
    )
    results["live_save_sha256_16_before"] = live_before.get("sha256_16")
    results["live_save_sha256_16_after"] = live_after.get("sha256_16")
    if live_before.get("exists") and not live_save_path().is_file():
        raise RuntimeError("Live save saves/abc.sim disappeared during the benchmark run.")

    print(results)
    return results


def _measure_sim334_leftovers() -> dict[str, float | int]:
    """Time leftover slices on a generated 4×8 world (temp .sim only)."""
    from backend.sim.parallel_day import _release_snapshot_files, _snapshot_via_vacuum

    previous = get_active_db_path()
    bench_path = _bind_temp_bench_db()
    db = SessionLocal()
    out: dict[str, float | int] = {}
    try:
        _advance_four_leagues_to_phase(db)
        db.commit()
        first_date = (
            db.query(Game.date)
            .filter(Game.status == "scheduled", Game.game_type == "regular")
            .order_by(Game.date)
            .limit(1)
            .scalar()
        )
        day_games = 0
        if first_date is not None:
            day_games = (
                db.query(Game)
                .filter(
                    Game.status == "scheduled",
                    Game.game_type == "regular",
                    Game.date == first_date,
                )
                .count()
            )
        out["fat_day_games"] = int(day_games)
        from backend import database as database_mod

        start = perf_counter()
        snapshot = _snapshot_via_vacuum(db)
        out["snapshot_ms"] = round((perf_counter() - start) * 1000, 2)
        start = perf_counter()
        _release_snapshot_files(snapshot)
        out["snapshot_release_ms"] = round((perf_counter() - start) * 1000, 2)

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_next_day(db, bulk=True)
            db.commit()
            out["bulk_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)
            out["bulk_fat_day_statements"] = counter.statements

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            advance_next_event(db, bulk=False)
            db.commit()
            out["next_event_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)
            out["next_event_fat_day_statements"] = counter.statements

        with count_queries(database_mod.engine) as counter:
            start = perf_counter()
            simulate_full_season(db)
            db.commit()
            out["four_league_rest_ms"] = round((perf_counter() - start) * 1000, 2)
            out["four_league_rest_statements"] = counter.statements
        print(
            f"SIM-334 leftovers snapshot_ms={out['snapshot_ms']} "
            f"snapshot_release_ms={out['snapshot_release_ms']} "
            f"bulk_fat_day_ms={out['bulk_fat_day_ms']} "
            f"next_event_fat_day_ms={out['next_event_fat_day_ms']} "
            f"four_league_rest_ms={out['four_league_rest_ms']}"
        )
        return out
    finally:
        db.close()
        try:
            bench_path.unlink(missing_ok=True)
        except OSError:
            pass
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="SIM-41 / SIM-548 simulation speed benches (temp .sim only).")
    parser.add_argument(
        "--preset",
        action="append",
        dest="presets",
        help=(
            "Benchmark label to run (repeatable): single_game, next_day, midseason, "
            "end_season, full_season, leftovers/sim334, postseason, offseason_to_new_year, "
            "cost_splits, baseline/sim548/gate, all. league_lines is the SIM-333 162-game "
            "stat check and is not part of all. leftovers is the SIM-334 4-league fat-day "
            "profile. baseline runs the SIM-548 gate suite."
        ),
    )
    parser.add_argument("--seed", type=int, default=None, help="Reserved for future RNG control (ignored).")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Shorter 8-game schedules; offseason bench stops after the first post-confirm event.",
    )
    parser.add_argument(
        "--copy-save",
        type=Path,
        default=None,
        help="Copy this .sim first and time offseason-to-new-year on the copy. Never mutates the source.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Write the result dict as JSON for the published report.",
    )
    args = parser.parse_args()
    results = run_benchmarks(presets=args.presets, quick=args.quick, copy_save=args.copy_save)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
