# Tournament Stage Config JSON

Reference for `TournamentStage.config` — the JSON object stored per stage and read by `backend/sim/tournament_engine.py`.

The Create Tournament form provides format-specific placeholders and client-side validation for bracket configs. The sim is the source of truth for runtime behavior.

---

## General rules

- Must be valid JSON (can be `{}` when sim has nothing to read)
- Pool play: **group names** in config must match `groups` rows on the stage **and** UI group names
- Bracket rounds are numbered from **1** = opening round (most teams)
- Best-of series use **odd** game counts: 1, 3, 5, 7, …
- `team_ids` in pool groups are typically injected at **sim time**, not at authoring time

---

## `pool_play`

### Purpose

Round-robin within named groups; all pairs play `games_per_pair` times.

### Schema

```json
{
  "groups": [
    { "name": "Group A", "team_ids": [1, 2, 3, 4] },
    { "name": "Group B", "team_ids": [5, 6, 7, 8] }
  ],
  "games_per_pair": 1,
  "tiebreakers": ["h2h", "run_diff", "game", "seed"]
}
```

| Key | Type | Required | Notes |
|-----|------|----------|-------|
| `groups` | array | Yes | Each object needs `name`; `team_ids` optional at author time |
| `groups[].name` | string | Yes | Must match `TournamentGroup.name` |
| `groups[].team_ids` | int[] | At sim | Team IDs to place in pool |
| `games_per_pair` | int | No | Default `1` |
| `keep_groups` | bool | No | When true, keep group membership across seasons |
| `tiebreakers` | string[] | No | Ordered criterion ids. **Omit** to keep the engine’s hardcoded ladder (H2H / mini-table → tiebreaker games → runs-per-out). Ids: `h2h`, `run_diff`, `runs_scored`, `runs_allowed`, `mini_table`, `game`, `runs_per_out`, `seed`. Same key is used for `swiss` stages. |

### Authoring example (no teams yet)

```json
{
  "groups": [
    { "name": "Pool A" },
    { "name": "Pool B" }
  ],
  "games_per_pair": 1
}
```

### Sim behavior (`_initialize_pool_stage`)

1. Creates/finds groups by name
2. Adds `TournamentEntry` rows for each `team_id`
3. Generates all pairings per group × `games_per_pair`
4. One `Game` + `TournamentGame` per pairing

### Advancement out of pool play

Use stage **advancement rules** with `qualifier_type: "top_n"` and matching `from_group`.

---

## `swiss` / `swiss_pool_race`

Same group ranking helper as pool play. Supports optional `tiebreakers` (same ids as pool play) plus `rounds` and `groups`. Omit `tiebreakers` for the engine default ladder. `swiss_pool_race` is the form's race-format variant and uses the same group ranking family.

---

## `single_elim` / `double_elim` / `triple_elim`

### Purpose

Bracket with optional per-round best-of series lengths.

### Schema

```json
{
  "team_count": 8,
  "seeded": true,
  "default_games": 1,
  "rounds": [
    { "round": 1, "games": 3 },
    { "round": 2, "games": 5 },
    { "round": 3, "games": 7 }
  ]
}
```

**Alternate syntax** — `matchups_by_round` object:

```json
{
  "team_count": 8,
  "seeded": true,
  "matchups_by_round": {
    "1": 3,
    "2": 5,
    "3": 7
  }
}
```

| Key | Type | Required | Notes |
|-----|------|----------|-------|
| `team_count` | int | No | Metadata / seeding hint |
| `seeded` | bool | No | Standard 1-vs-N seeding when true |
| `default_games` | int | No | Fallback series length; `1` = single game |
| `rounds` | array | No | `{ round, games }` per bracket round |
| `matchups_by_round` | object | No | Map round number → odd game count |
| `series_wins` | object | Runtime | Auto-populated: slot → team win counts |
| `loss_counts` | object | Runtime | Double elim only: team bracket losses |

### Series length resolution (`_round_series_length`)

Priority order for round `N`:

1. `rounds[]` entry where `round == N`
2. `matchups_by_round[N]` or `matchups_by_round["N"]`
3. `default_games` (default `1`)

### Bracket round numbering (8-team example)

| Round | Teams in round | Typical name |
|-------|----------------|--------------|
| 1 | 8 → 4 | Quarterfinals |
| 2 | 4 → 2 | Semifinals |
| 3 | 2 → 1 | Final |

Maps to `current_bracket_round` on the stage during sim.

### Multi-elimination extras

- Losers accrue entries in `loss_counts`
- Team eliminated at `loss_counts >= 2` for double elimination, or `>= 3` for triple elimination
- Survivors from the losers/drop lanes can advance per `_teams_advancing_from_round`

### Client validation (Create Tournament form)

- `rounds[].games` must be odd and ≥ 1 (or exactly 1)
- `matchups_by_round` values must be odd
- `default_games` must be `1` or odd

### Seeded WBC example (from `seed.py`)

```json
{
  "team_count": 8,
  "seeded": true,
  "rounds": [
    { "round": 1, "games": 3 },
    { "round": 2, "games": 5 },
    { "round": 3, "games": 7 }
  ]
}
```

---

## `best_of_series`

### Purpose

Standalone best-of stage (not full bracket tree).

### Schema

```json
{
  "matchups": [
    { "games": 7 }
  ]
}
```

| Key | Type | Notes |
|-----|------|-------|
| `matchups` | array | Sim uses **first entry** today (WIP limitation) |
| `matchups[].games` | int | Odd best-of length |

> **WIP:** Only the first matchup in the list is fully wired.

---

## `round_robin` (legacy)

The sim still includes `round_robin` in its pool-stage set and `seed_data.py` still has a `round_robin_stage(...)` helper for legacy/world-builder authoring. New form-created events should use **`pool_play`** instead; schema migration rewrites persisted `round_robin` stages to `pool_play`.

Do not author new `round_robin` stages from the Create Tournament UI: it is no longer a form option. Existing/raw rows still execute all-play-all through the pool engine when present.

---

## Runtime config mutation

During bracket sim, the engine writes back to `stage.config`:

- `series_wins` — per-slot win counts per team
- `loss_counts` — double elim bracket losses

These are managed by the sim; do not hand-edit during active tournaments.

---

## Postseason / GAC initialization order

When a stage initializes (`initialize_stage`):

1. If tournament `type == "postseason"` → `assemble_postseason_entries()` from `entry_config`
2. If tournament has inbound qualifier spots → `assemble_tournament_from_qualifiers()`
3. Format-specific init (pool or bracket)

---

## Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| Pool stage has no games | `team_ids` empty in config groups |
| Bracket stuck mid-round | Series not decided — check `series_wins` in DB config |
| Wrong best-of length | Round not listed — falls back to `default_games` |
| Advancement sends nobody | `from_group` string mismatch with group name |
| `round_robin` does nothing | Verify the row exists; legacy `round_robin` is pool-wired, but new stages should use `pool_play` |

---

## Quick copy-paste templates

**Minimal single elim (one-game rounds):**

```json
{ "team_count": 8, "seeded": true, "default_games": 1 }
```

**Escalating best-of:**

```json
{
  "team_count": 8,
  "seeded": true,
  "default_games": 1,
  "rounds": [
    { "round": 1, "games": 3 },
    { "round": 2, "games": 5 },
    { "round": 3, "games": 7 }
  ]
}
```

**Double elim with object syntax:**

```json
{
  "team_count": 8,
  "seeded": true,
  "matchups_by_round": { "1": 3, "2": 5, "3": 7 }
}
```

**Pool play:**

```json
{
  "groups": [{ "name": "Group A" }, { "name": "Group B" }],
  "games_per_pair": 1
}
```
