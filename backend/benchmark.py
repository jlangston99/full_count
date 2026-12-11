"""
FILE GUIDE — simulation performance benchmarks
==============================================
What this file does:
    Times how long key simulation operations take and counts SQL statements:
    one game, one league day, midseason, end of season, and a full season on a
    6+8-team world (SIM-41 target shape). Always uses a temporary .sim — never
    the player's active save.

Who calls it:
    Run directly as a script (`python -m backend.benchmark`) or from dev tooling.
    Not used during normal gameplay.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from time import perf_counter

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, get_active_db_path, init_db, rebind_engine
from backend.models import CurrentSeasonState, Game
from backend.perf import count_queries
from backend.seed import reset_database
from backend.sim.calendar import (
    advance_next_event,
    advance_to_season_milestone,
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
    }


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


def _advance_to_league_phase(db) -> None:
    """Drive into league phase; create 6+8 clubs when the seed world has none."""
    _seed_six_plus_eight_world(db)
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


def run_benchmarks(*, presets: list[str] | None = None) -> dict[str, float | int]:
    """Run selected timing benchmarks and print/return results."""
    raw = presets or ["all"]
    wanted = {p.replace("-", "_") for p in raw}
    run_all = "all" in wanted
    results: dict[str, float | int] = {}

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

    previous = get_active_db_path()
    try:
        for label, action in suite:
            if not run_all and label not in wanted:
                continue
            results.update(_measure(label, action, prepare=_advance_to_league_phase))
    finally:
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)

    if run_all and results.get("full_season_statements", 0) < 10:
        raise RuntimeError(
            f"full_season benchmark looks empty ({results.get('full_season_statements')} statements); "
            "world may not have reached league phase."
        )

    if "full_season_ms" in results:
        print(
            f"SIM-298 rest-of-season wall_ms={results['full_season_ms']} "
            f"statements={results.get('full_season_statements')}"
        )

    if "leftovers" in wanted or "sim334" in wanted:
        results.update(_measure_sim334_leftovers())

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

        start = perf_counter()
        snapshot = _snapshot_via_vacuum(db)
        out["snapshot_ms"] = round((perf_counter() - start) * 1000, 2)
        start = perf_counter()
        _release_snapshot_files(snapshot)
        out["snapshot_release_ms"] = round((perf_counter() - start) * 1000, 2)

        start = perf_counter()
        simulate_next_day(db, bulk=True)
        db.commit()
        out["bulk_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)

        start = perf_counter()
        advance_next_event(db, bulk=False)
        db.commit()
        out["next_event_fat_day_ms"] = round((perf_counter() - start) * 1000, 2)

        start = perf_counter()
        simulate_full_season(db)
        db.commit()
        out["four_league_rest_ms"] = round((perf_counter() - start) * 1000, 2)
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
    parser = argparse.ArgumentParser(description="SIM-41 style simulation speed benches (temp .sim only).")
    parser.add_argument(
        "--preset",
        action="append",
        dest="presets",
        help=(
            "Benchmark label to run (repeatable): single_game, next_day, midseason, "
            "end_season, full_season, leftovers/sim334, all. league_lines is the "
            "SIM-333 162-game stat check and is not part of all. leftovers is the "
            "SIM-334 4-league fat-day profile."
        ),
    )
    parser.add_argument("--seed", type=int, default=None, help="Reserved for future RNG control (ignored).")
    args = parser.parse_args()
    run_benchmarks(presets=args.presets)


if __name__ == "__main__":
    main()
