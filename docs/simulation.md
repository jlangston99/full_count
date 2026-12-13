# Simulation

Calendar phases, day-by-day league sim, tournament stages, bulk performance mode, and schedule generation.

---

## Season phases

`PHASE_SEQUENCE` in `backend/sim/calendar.py`:

```text
offseason
intl_phase_i → intl_phase_ii → intl_phase_iii
preseason_phase_i → preseason_phase_ii → preseason_phase_iii
league
postseason_i → postseason_ii
gac
```

Legacy alias: `playoffs` → `postseason_i`.

`CurrentSeasonState` tracks:

| Field | Meaning |
|-------|---------|
| `season` | Current year (starts `2000` in seed) |
| `current_phase` | One of above |
| `phase_day` | Day index within phase |
| `current_date` | Sim calendar date |
| `paused_for_review` | True after single-step sim — UI review gate |

---

## Sim entry points (API)

| Endpoint | Behavior |
|----------|----------|
| `POST /api/sim/next-event` | One calendar event (synchronous; respects `paused_for_review`) |
| `POST /api/sim/next-day` | One league game-day (synchronous) |
| `POST /api/sim/next-bracket-round` | Tournament bracket round helper |
| `POST /api/sim/advance-days` | Bulk N events — **background job** by default |
| `POST /api/sim/to-season-milestone` | Bulk to named milestone (`midseason`, `end_season`, `next_round`, …) |
| `POST /api/sim/to-date` | Bulk league days to ISO date |
| `POST /api/sim/full-season` | Bulk through remaining league phase |
| `POST /api/sim/offseason-confirm` | Apply offseason Confirm as a **background job** by default; Calendar polls the current step. `{ "sync": true }` keeps the in-process apply. |
| `POST /api/sim/jobs` / `GET …/jobs/active` / `POST …/cancel` | Job enqueue, poll, cancel |
| `POST /api/sim/process-season-end` | Promotion/relegation + history |
| `POST /api/sim/reset-world` | Re-seeds the active `.sim` from its source template (destructive; dirty worlds need save/confirm); season 2000, offseason day 1 |

Pass `{ "sync": true }` (or set `OOTP_SIM_SYNC=1`) to run bulk endpoints in-process for tests.

---

## Background simulation jobs

Long bulk runs are durable `SimulationJob` rows (`backend/sim/jobs.py`):

1. Enqueue creates a `queued` row and spawns a Windows-safe worker (`multiprocessing` spawn context).
2. Worker tracks `worker_pid` + `heartbeat_at`; progress checkpoints update percent/message.
3. Checkpointed advances (`_advance_events_with_checkpoints`) commit every N events (default 8), not every event — cancel is cooperative at those batch boundaries. League milestones (`midseason`, `end_season`) use this path too (not a single giant in-process commit). League jobs skip world-wide bracket repair; tournamentish steps still repair at batch flush.
4. Bulk hot path also batches box-score inserts, warms SimDayCache (roster/skills + recent SPs) per day, and skips logo-heavy team payloads when `write_logs=False`.
5. Only one active (`queued`/`running`) job is allowed — second enqueue → HTTP 409.
6. On backend startup, `recover_stale_simulation_jobs()` marks orphaned jobs **failed** with a resumable message (does not permanently block future sims).
7. Cancel sets a cancel flag; the worker exits at the next checkpoint and persists `cancelled`.

UI: `App.jsx` polls `/api/sim/jobs/active` and shows progress; Bulk Sim buttons enqueue milestones.

---

## What `next-event` does per phase

| Phase | Action |
|-------|--------|
| `offseason` | Offseason development |
| `intl_*` / `preseason_*` | Next tournament stage event in that phase |
| `league` | Sim all regular games on next scheduled date |
| `postseason_i` / `postseason_ii` / `gac` | Bracket/tournament phase events |

Legacy alias: `playoffs` → `postseason_i`.

---

## Single-step vs bulk mode

Controlled by `bulk: bool` parameter inside calendar functions.

| Aspect | Single-step (`bulk=False`) | Bulk (`bulk=True`) |
|--------|---------------------------|---------------------|
| Game logs | Written (`write_logs=True`) | Skipped (`write_logs=False`) |
| DB flush per game | Yes | Batched |
| `SimulationResult` row | Stored each event | Deferred |
| `paused_for_review` | Set `True` after event | Stays `False` during run |
| Stats rollup | Per event | `_finalize_bulk_advance()` at end |

### Bulk finalization

After bulk runs (`advance-days`, `to-date`, `full-season`, milestones):

```python
_finalize_bulk_advance(db, state, steps_advanced):
    rollup_player_season_stats(db, season)
    state.paused_for_review = True
```

One stats rollup at the end — **much faster** for long sims.

### When to use which

| Use case | Mode |
|----------|------|
| UI "Sim to next event" with review | Single-step |
| Fast-forward season / many days | Bulk endpoints |
| Debugging box scores | Single-step |

### Performance tips

1. Prefer `POST /api/sim/advance-days` with `{ "days": 30 }` over 30× next-event
2. Use `to-season-milestone` `{ "milestone": "end" }` for full season
3. Avoid bulk during active UI debugging of latest results
4. SQLite on OneDrive severely slows bulk — move repo local

`MAX_ADVANCE_STEPS = 5000` caps per request.

---

## League game simulation

`simulate_next_day`:

1. Finds next `Game` where `status=scheduled`, `game_type=regular`
2. Simulates all games on that date
3. Advances `phase_day` and `current_date`
4. When no games left → advances phase to `postseason_i`

Empty schedule days still increment phase_day (bye days).

---

## Tournament simulation

| Endpoint | Function |
|----------|----------|
| `POST /api/tournaments/{id}/sim-stage` | Sim next incomplete stage |
| Calendar phase events | Auto-picks tournaments matching current phase |

Stage sim:

- `pool_play` → `simulate_pool_stage` (all pool games)
- Brackets → `simulate_bracket_round` (one round at a time)

See [tournament-config-json.md](tournament-config-json.md).

---

## League schedule generation

`backend/sim/schedule.py` → `generate_league_schedule(db, league_id, season, start_date)`

Called during **seed**, year rollover (`prepare_new_season`), and league creation/edit paths: `POST /api/leagues` / Edit League regenerate the current season's remaining scheduled regular games when the league has ≥2 teams (and repair paths can schedule new clubs into the next season). It does not rewrite already-played games.

### Algorithm

1. Delete existing `scheduled` regular games for league+season
2. Build pairing list from config:
   - **total_games:** greedy random pairing until each team reaches target
   - **by_opponent_class** without `total_games`: all team pairs × exact games per opponent class
   - **by_opponent_class** with `total_games`: class counts are minimums; ratio-scale toward the max (vDiv-first unit step), then polish +1 in order vDiv → vSL → vOL; hard-cap so no team exceeds `total_games`; non-blocking warnings on conflict / shortfall
3. Shuffle pairings
4. Assign to calendar dates — no team plays twice same day (with force fallback)
5. Insert `Game` rows `status=scheduled`, `game_type=regular`

### Opponent class game counts

| Relationship | Config key |
|--------------|------------|
| Same division | `games_vs_division` |
| Same subleague, different division | `games_vs_same_subleague` |
| Different subleague | `games_vs_other_subleague` |

Optional `total_games` on this mode is a per-team max (SIM-418 soft B). Example: 10 teams / 2×5 divisions, mins 10/5/0, max 100 → effective 16/7/0 (~99 games).

---

## Stats rollup

`rollup_player_season_stats` aggregates box scores into `PlayerSeasonStats`.

Rate stats recomputed in `backend/stats_metrics.py`:

- Batting: AVG, OBP, SLG, OPS, OPS+, wOBA
- Pitching: ERA, WHIP, ERA+, FIP, FIP-, K/9, BB/9, RA

Leaderboards read these — see Leaderboards section in [api-reference.md](api-reference.md).

---

## Season end

`process_season_end(season)`:

1. Writes `TeamSeasonHistory`
2. Applies `bottom_n` / `top_n` relegation rules
3. Returns `{ applied_moves, warnings }`

Does not advance season year by itself — verify phase transitions via calendar sim.

---

## Latest results

`GET /api/results/latest` — most recent `SimulationResult`.

In bulk mode, results are batched — latest may summarize many days. Known UX gap: the season year may not advance.

---

## Reset world

`POST /api/sim/reset-world` → `world_io.reset_active_world()` → `reset_database(seed_profile=...)`.

It **does** reset an existing active world by re-seeding from its `source_template` (or the `empty` profile for non-builtin sources), preserving the world name/path and marking the save dirty. Dirty worlds require saving first or passing `confirm_discard=true` to the endpoint. Use this for an intentional clean restart; use the manual DB delete in [dev-setup.md](dev-setup.md) when working on the raw default `ootp_sim.sqlite3` instead of a managed `.sim` save.

---

## Phase window seed data

From `seed.py`:

```python
PHASE_WINDOWS = [
    ("offseason", 1, 1, "pending"),
    # ... intl, preseason ...
    ("league", 1, 162, "in_progress"),
    ("postseason_i", 1, 31, "pending"),
    ("postseason_ii", 1, 31, "pending"),
    ("gac", 1, 31, "pending"),
]
```

Fresh seeds typically start in **offseason**. Benchmarks and day/season timing should advance into `league` first (`backend/benchmark.py`).

---

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| Sim appears stuck | `paused_for_review=True` — call next-event again or use bulk |
| Bulk button does nothing / 409 | Another job is `queued`/`running` — wait, cancel, or recover on restart |
| Job stuck after crash | Startup recovery marks it failed; retry the bulk action |
| No games simmed | No scheduled games on next date / still in offseason |
| Stats look stale after bulk | Rollup runs at end — wait for finalize / job completion |
| Tournament stage empty | No entries — check entrants/qualifiers |
| Very slow sim | Single-step with full logs; OneDrive locking |
| BQ shows a premade/built-in ladder | Expected: SIM-488 removed the built-in pack; only custom `_extra` rows exist. See [bq-ladder.md](bq-ladder.md) |

## Verification commands

```powershell
.\.venv\Scripts\python.exe -m backend.benchmark --help
.\.venv\Scripts\python.exe -m backend.benchmark --preset league_lines
.\.venv\Scripts\python.exe -m backend.benchmark --preset baseline
node --test frontend/src/lib/standingsSpotMarker.test.js
```

---

## Related

- [qualifiers-and-berths.md](qualifiers-and-berths.md) — tournament entry assembly
- [postseason-invites.md](postseason-invites.md) — playoff entrants
- [promotion-relegation.md](promotion-relegation.md) — season end moves
