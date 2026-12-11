# Qualifiers and Berths

The codebase uses three **distinct** concepts that are easy to conflate. Each has different storage, UI, and sim resolution paths.

---

## Summary table

| Concept | Question it answers | Stored as | Configured on Create Tournament? |
|---------|---------------------|-----------|----------------------------------|
| **1. Tournament entrants** | Who plays *in* this tournament? | `TournamentEntry`, pool `team_ids`, `entry_config` | **League Entrants** (postseason) or pool `team_ids` at sim time |
| **2. Stage advancement** | Who moves from stage 1 → stage 2 *inside* this event? | `TournamentAdvancementRule` | Yes — inside each stage |
| **3. Downstream berths** | What slots does this event award *elsewhere*? | `QualifierSpot` | Yes — Downstream Berths section |

---

## 1. Tournament entrants

### What it is

The actual teams competing in a tournament for a given season.

### How teams get in

| Path | When | Mechanism |
|------|------|-----------|
| Pool play `team_ids` | Sim initializes pool stage | `config.groups[].team_ids` in stage config |
| Postseason `entry_config` | Sim initializes first stage | `resolve_entry_config_teams()` — see [postseason-invites.md](postseason-invites.md) |
| Downstream qualifier assembly | Target tournament starts | `assemble_tournament_from_qualifiers()` |
| Manual assignment | Any time | `PATCH` qualifier spot with `team_id` |
| Postseason auto-entries | First stage init | `assemble_postseason_entries()` |

### What it is NOT

- Stage advancement rules (internal movement only)
- Downstream berths (outbound promises to other tournaments)

### UI surfaces

- **Not** on Create Tournament form (except downstream section which is outbound only)
- Qualifier Berths page: `/gac-qualifiers` — shows **inbound** slots for a season
- Per-tournament: `/tournaments/{id}/qualifiers` — outbound berths **from** this event

---

## 2. Stage advancement rules

### What it is

Rules for moving teams between stages **within the same tournament**.

### Model

`TournamentAdvancementRule`:

| Field | Meaning |
|-------|---------|
| `from_stage_id` | Source stage |
| `to_stage_id` | Destination stage |
| `from_group_id` | Optional — pool group |
| `to_group_id` | Optional — target group |
| `qualifier_type` | `top_n`, `winner`, `series_winner` |
| `spots` | How many teams |

### Sim-supported advancement types

```
top_n           — top N from pool standings (requires from_group)
winner          — bracket round winner
series_winner   — best-of series winner
```

Form options also expose `rank_n`, `round_winners`, and `race_qualified`; older enum values such as `loser` / `wildcard_best_record` should not be assumed without checking a specific stage engine.

### Example — WBC flow

```text
Stage 1 (pool_play): Group A, Group B
  Advancement: top_n, 2 spots per group → Stage 2

Stage 2 (single_elim): 8-team bracket
```

### Authoring CSV (section 3)

```csv
stage,from_group,qualifier_type,spots,to_stage,to_group
1,Group A,top_n,2,2,
1,Group B,top_n,2,2,
```

---

## 3. Downstream berths (QualifierSpot)

### What it is

A promise that when **this** tournament (or league) completes, N teams of a given type earn slots in a **target** tournament.

### Model

`QualifierSpot`:

| Field | Meaning |
|-------|---------|
| `source_tournament_id` | Event that produces the berth |
| `source_league_id` | Alternative source (league-based berths) |
| `target_tournament_id` | Destination event (`null` = pending / to-be-created) |
| `target_season` | Season year for pending targets |
| `qualifier_type` | How to resolve team — see types below |
| `spots` | Number of teams |
| `assigned_team_id` | Manual override |
| `status` | `pending`, `confirmed`, etc. |
| `notes` | Authoring text only |

### Berth types (`GACQualifierType` / downstream UI)

```
tournament_winner
tournament_runner_up
tournament_top_n
league_champion
league_runner_up
league_top_n
defending_champion
user_assigned
```

### Resolution (`resolve_qualifier_spots`)

Priority per spot:

1. `assigned_team_id` if set
2. Else if `source_league_id` — top team by W-L from that league
3. Else if `source_tournament_id` — entry with `status == "champion"`
4. Cap: max **16** teams returned

### Target tournament dropdown (generic)

Create Tournament no longer hard-codes GAC. The dropdown lists:

- All tournaments matching the authored **season**
- **"Tournament to be created"** → `target_tournament_id: null`

Pending spots match at assembly time:

```python
QualifierSpot.target_tournament_id.is_(None) AND target_season == tournament.season
```

### GAC page behavior

`/gac-qualifiers` calls `GET /api/gac/qualifiers/{season}`:

- If a tournament with `phase == "gac"` exists, filters spots to that target
- Optional query `?target_tournament_id=` for any target
- Legacy `/gac` URLs still route here

> **Note:** WBC (national/club mix) appearing in GAC qualifier lists is a **data design issue** — filter sources when authoring berths. The page lists all `QualifierSpot` rows for the season/target.

### Seeded example

From the seed specs/pipeline (`seed_data.py`, `seed.py`, `postseason_seed.py`) on profiles that include those events:

```text
Source: World Baseball Classic (id from seed)
Target: Global Assembly of Champions (phase=gac)
Type: tournament_winner
Spots: 1
Notes: "World Baseball Classic champion earns an automatic berth."
```

The default `commissioner` seed profile has no club leagues/tournaments yet; use the `full`/`eight-league` or `super-test` profiles/templates when checking seeded examples.

---

## Assembly timeline

```mermaid
flowchart TD
    A[Tournament created] --> B{First stage init}
    B -->|postseason| C[assemble_postseason_entries]
    B -->|has inbound QualifierSpots| D[assemble_tournament_from_qualifiers]
    B -->|pool_play| E[Read team_ids from config]
    C --> F[simulate stage]
    D --> F
    E --> F
    F --> G[Stage complete]
    G --> H[Apply advancement rules]
    H --> I[Next stage or tournament complete]
    I --> J[Resolve outbound QualifierSpots]
```

---

## Manual assignment API

```http
PATCH /api/tournaments/{tournament_id}/qualifiers/{spot_id}
Content-Type: application/json

{ "team_id": 42 }
```

Also:

```http
PATCH /api/gac/qualifiers/{spot_id}
```

Sets `assigned_team_id` and `status: "confirmed"`.

---

## Common mistakes

| Mistake | Reality |
|---------|---------|
| Adding downstream berth to "invite" teams to this tournament | Berths are **outbound** only |
| Using advancement rules for GAC slots | Use `QualifierSpot` rows |
| Expecting pending target to fill before target exists | Sim waits until target tournament is in DB |
| Confusing relegation `wildcard` with tournament wildcard | Relegation wildcard is standings coloring only |

---

## Related docs

- [create-tournament.md](create-tournament.md) — UI workflow
- [postseason-invites.md](postseason-invites.md) — `entry_config` for league playoffs
- [tournament-config-json.md](tournament-config-json.md) — pool `team_ids`
- [bq-ladder.md](bq-ladder.md) — unrelated milestone rows (don't confuse BQ rungs with berths)
