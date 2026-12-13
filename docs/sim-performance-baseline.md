# Simulation performance baseline (SIM-548)

Phase 2 of SIM-495. This is a **measurement gate**, not a native rewrite. Later Rust/C++ work is allowed only if this report shows a CPU/engine hot path that Python optimization cannot reasonably fix.

The harness lives in `backend/benchmark.py` and always binds a disposable `.sim`. It never opens `saves/abc.sim` for writing. The optional large-save path copies that file first.

## How to run the gate

Check the live API is idle before a long bench:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/sim/jobs/active
```

Then, from the repo root:

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --preset baseline --json-out docs/sim-performance-baseline.json
```

Optional live-shaped copy (never mutates the original):

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --preset offseason_to_new_year --copy-save saves/abc.sim --json-out docs/sim-performance-live-copy.json
```

`--copy-save` drives the copy to an unconfirmed offseason when the source is mid-year. On the 12 Dec 2026 `abc.sim` that remaining year is large (see below); the recorded live-shaped number is one bulk tournament event on a copy.

Focused tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_sim495_benchmark.py -q
```

`--quick` uses 8-game schedules and stops the offseason bench after the first post-confirm event. The published numbers below are the full 30-game gate, not `--quick`.

## Methodology

1. Record OS, CPU count, Python, SQLite, and WAL pragmas on a freshly bound temp `.sim`.
2. Seed the default world, add the SIM-41 6+8 club leagues (30-game schedules, 4-team single-game playoffs), and advance into league phase.
3. Time each named shape on a **new** temp world so earlier presets cannot warm the later ones:
   - `single_game` — one regular-season game (interactive logs on)
   - `next_day` — one 6+8 league day (bulk)
   - `full_season` — rest of the 6+8 regular season
   - leftover fat day — SIM-334 4×8 world snapshot, bulk fat day, next event, four-league rest of season
   - `postseason` — one bulk calendar event after the 6+8 regular season has ended
   - `offseason_to_new_year` — `confirm_offseason` after a played 6+8 year, then bulk-advance until the new year reaches league phase
4. Cost splits on disposable worlds, after club rosters exist:
   - ORM hydration of both clubs, active rosters, and skills for one game
   - engine CPU with `persist=False` / `write_logs=False` (PA math, no box writes)
   - ORM persist of one game (`persist=True`)
   - SQLite `COMMIT` after a bulk league day
   - snapshot create/release (`_snapshot_via_vacuum`)
   - cold vs warm worker fat day on the 4×8 world (pool shutdown, then a second day)
5. Count SQL statements with `backend.perf.count_queries` for every named shape.
6. Fingerprint `saves/abc.sim` before and after. The harness never binds that path. A hash change during a long run can come from the live API saving the open world; the copy-path probe confirmed the original hash stayed `533f345b49342e1a`.

Prepare work (seeding, finishing a season, driving to postseason/offseason) is **not** included in the timed window.

Cost-split numbers were remeasured after the hydrate probe filled empty club rosters. Named-shape timings are from the same idle-API gate run.

## Machine / runtime

| Field | Value |
|-------|-------|
| OS | Windows-11-10.0.26300-SP0 |
| Python | 3.13.1 |
| CPU count | 32 |
| SQLite | 3.45.3 |
| journal_mode | wal |
| synchronous | 1 (`NORMAL`) |
| wal_autocheckpoint | 1000 |
| `OOTP_SIM_DAY_WORKERS` | unset (auto, up to 8) |

## Raw timings

Gate run: 12 Dec 2026, API idle (`/api/sim/jobs/active` reported `sim_busy: false`). Disposable 6+8 / 4×8 worlds. Raw dict: [sim-performance-baseline.json](sim-performance-baseline.json).

| Shape | Wall ms | SQL statements |
|-------|---------|----------------|
| one game (`single_game`) | 3361.54 | 402 |
| league day (`next_day`) | 16062.72 | 2045 |
| midseason | 30415.09 | 3414 |
| end of league season | 50611.78 | 5424 |
| full season (`full_season`) | 46180.36 | 5573 |
| fat-day snapshot create | 310.01 | — |
| fat-day snapshot release | 1340.71 | — |
| bulk fat day (16 games) | 48546.91 | 4394 |
| interactive next event on fat world | 2582.55 | 3275 |
| four-league rest of season | 53804.03 | 5204 |
| postseason stage/day | 672.48 | 246 |
| offseason-to-new-year | 28767.32 | 68250 |

### Cost splits

| Cost | Wall ms | SQL statements |
|------|---------|----------------|
| ORM hydrate (one game, 36 players) | 88.40 | 5 |
| Engine CPU (`persist=False`) | 386.19 | 33 |
| ORM persist (one game) | 2127.45 | 307 |
| SQLite commit after league day | 21.93 | 0 |
| Snapshot create | 379.72 | — |
| Snapshot release | 1279.13 | — |
| Worker cold fat day | 36153.38 | 4361 |
| Worker warm fat day | 2153.37 | 665 |

SQLite `COMMIT` itself issued no counted cursor statements; the 22 ms is wall time only.

### Live-shaped copy

`saves/abc.sim` on this machine: 256 nations, 422 teams, 114582 players, season 2005, phase `event`, date 2005-03-08, 8264 scheduled regular games still ahead. The original hash stayed `533f345b49342e1a` across the copy probe.

| Shape | Wall ms | SQL statements |
|-------|---------|----------------|
| one bulk tournament event on a copy (`Africa Cup` finals) | 13466.62 | 503 |

Offseason Confirm on that 256-nation world was not timed in this gate because the save is mid-year. SIM-545 owns Confirm speed. Rerun `--copy-save saves/abc.sim` when the copy can reach offseason without a full remaining season, or after SIM-545 lands.

## Bottleneck verdict

**Dominant bottleneck: ORM I/O and process/snapshot overhead, not plate-appearance math.**

Evidence from this machine:

- Engine-only PA math for one game is **386 ms**. Persisting that same game is **2127 ms**. Most of a completed game is roster/stat/box writes, not the inning loop.
- Offseason-to-new-year on the disposable world is **28.8 s** and **68250** SQL statements — statement volume, not CPU math.
- First fat day after a cold worker pool is **36.2 s**; the next warm fat day is **2.2 s**. Spawn/snapshot/startup dominates the first parallel slate.
- SQLite `COMMIT` is **22 ms**. Snapshot create is **380 ms**; Windows snapshot cleanup is about **1.3 s**.

A native rewrite of the game engine would chase the 386 ms PA loop while leaving the larger ORM write path, 68k-statement offseason, and 36 s cold worker day in Python. Phase 3 native compilation is **not** justified by this baseline. Next evidence-based work is ORM/write batching, offseason statement count, and worker-pool reuse — not Rust/C++.

This story does not add native code.

## Isolation

- Default benches use `tempfile` `.sim` files outside `saves/`.
- `--copy-save` copies the source (and WAL sidecars) into a temp directory, then binds the copy.
- Pytest covers disposable presets, copy isolation, and refusal to bind `saves/abc.sim`.
