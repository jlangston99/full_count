# Postseason League Invites

How **postseason** tournaments select teams from league standings via `entry_config`.

**Implementation status:** Backend and **Create Tournament → League Entrants** form UI are implemented. You can also use **JSON API** or **CSV `entry_config_json`**.

---

## Overview

When `tournament.type == "postseason"`:

1. `league_id` is **required**
2. Optional `entry_config` JSON defines who gets invited from standings
3. On first stage init, `assemble_postseason_entries()` creates `TournamentEntry` rows
4. Teams are seeded per `entry_config.seeding`

Source: `backend/sim/postseason_entries.py`

---

## When entries are created

```python
def assemble_postseason_entries(db, tournament):
    # Skips if entries already exist
    # Requires at least one stage
    # Uses first stage (lowest stage_number)
```

Called from `initialize_stage()` before pool/bracket setup.

If entries are created, tournament `status` → `in_progress`.

---

## `entry_config` schema

```json
{
  "rules": [
    {
      "scope": "division",
      "scope_id": 3,
      "selection": "top_n",
      "spots": 2,
      "after": 0
    },
    {
      "scope": "subleague",
      "scope_id": 1,
      "selection": "top_n",
      "spots": 1,
      "after": 0
    },
    {
      "scope": "league",
      "scope_id": null,
      "selection": "wildcard",
      "spots": 2,
      "after": 4
    }
  ],
  "seeding": {
    "order": "rule_order",
    "bracket": "standard"
  }
}
```

### Rule fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `scope` | string | Yes | `division`, `subleague`, or `league` |
| `scope_id` | int \| null | Conditional | Division or subleague ID; `null` for whole league |
| `selection` | string | Yes | `top_n` or `wildcard` |
| `spots` | int | Yes | How many teams to take |
| `after` | int | No | Skip first N teams in pool (wildcard offset); default `0` |

### Scope IDs

`scope_id` is the database ID of `LeagueDivision` or `LeagueSubLeague`, **not** the name string. When authoring via API, look up IDs from `GET /api/leagues/{id}/divisions`.

---

## Selection modes

### `top_n`

Takes the top `spots` teams from the scoped standings pool (sorted by wins desc, losses asc, name).

```json
{
  "scope": "division",
  "scope_id": 5,
  "selection": "top_n",
  "spots": 2,
  "after": 0
}
```

→ Division winner + runner-up (if 2 spots).

### `wildcard`

Takes `spots` teams from the scoped standings pool.

When **earlier rules have already invited teams** (typical: division `top_n` winners), the wildcard pool is the scoped standings **minus those teams**, and the engine takes the top `spots` remaining by record. The `after` offset is **not** applied in that case — division winners are excluded instead of skipped by rank.

When the wildcard rule is the **only** rule (or nothing is selected yet), `after` skips the first `after` teams in the pool, then takes `spots` teams (legacy league-wide slice).

```json
{
  "scope": "league",
  "scope_id": null,
  "selection": "wildcard",
  "spots": 2,
  "after": 4
}
```

→ With no prior rules: teams ranked 5th and 6th league-wide (`after: 4` skips the first 4).

**Use case:** Division winners auto-qualify (`top_n` per division) + league-wide wildcards for the best remaining records.

**Seeding:** With `"order": "league_standing"`, all invited teams are re-seeded by overall league record after selection. A wildcard with 95 wins seeds above a division winner with 82 wins.

---

## Seeding

| `seeding.order` | Behavior |
|-----------------|----------|
| `rule_order` (default) | Seed in order rules added teams; with wildcards, `wildcards_seeded_last: true` keeps division/subleague winners above wildcards |
| `league_standing` | Sort invited teams by overall league rank (wildcards can seed above weaker division winners). Do **not** force `wildcards_seeded_last` in this mode |
| `division_standing` | Sort by division rank, then league rank |

Create/Edit League expose this as **Seeding order**: winners-first (default) vs by league standing. Edit Tournament / Club Entrants use the same `seeding.order` values.

| `seeding.bracket` | Status |
|-------------------|--------|
| `standard` | Stored; bracket seeding uses engine defaults |

---

## Standings sort

All pools use:

```python
sorted(teams, key=lambda t: (-t.wins, t.losses, t.name, t.nick_name))
```

Uses **current** `Team.wins` / `Team.losses` on the team row — i.e. live standings at sim time.

---

## Full postseason tournament example

```json
{
  "name": "Pacific Baseball League Playoffs",
  "type": "postseason",
  "season": 2000,
  "phase": "playoffs",
  "league_id": 1,
  "status": "upcoming",
  "entry_config": {
    "rules": [
      {
        "scope": "division",
        "scope_id": 1,
        "selection": "top_n",
        "spots": 1,
        "after": 0
      },
      {
        "scope": "division",
        "scope_id": 2,
        "selection": "top_n",
        "spots": 1,
        "after": 0
      },
      {
        "scope": "league",
        "scope_id": null,
        "selection": "wildcard",
        "spots": 2,
        "after": 2
      }
    ],
    "seeding": {
      "order": "league_standing",
      "bracket": "standard"
    }
  },
  "stages": [
    {
      "stage_number": 1,
      "name": "Playoff Bracket",
      "format": "single_elim",
      "config": {
        "seeded": true,
        "default_games": 1,
        "rounds": [
          { "round": 1, "games": 5 },
          { "round": 2, "games": 7 },
          { "round": 3, "games": 7 }
        ]
      },
      "groups": [],
      "advancement_rules": []
    }
  ]
}
```

Interpretation (example):

- Top 1 from each of two divisions → 2 teams
- 2 wildcards from league ranks 3–4 (`after: 2` skips top 2)
- 4 teams total enter single-elim bracket

---

## CSV import

Add `entry_config_json` to section 1 (escaped JSON string):

```csv
tournament_name,type,season,phase,is_recurring,recurrence_years,league_id,entry_config_json
PBL Playoffs,postseason,2000,playoffs,false,,1,"{\"rules\":[{\"scope\":\"division\",\"scope_id\":1,\"selection\":\"top_n\",\"spots\":2,\"after\":0}],\"seeding\":{\"order\":\"rule_order\",\"bracket\":\"standard\"}}"
```

---

## Validation (Create Tournament)

From `validateTournamentForm` (implemented in the form):

- Club `postseason_i` (including legacy `postseason`) requires `league_id`; `postseason_ii` can instead be club/berth-driven
- At least one entry rule required
- Each rule needs scope, selection, spots
- Division/subleague scope needs `scope_id`
- `seeding.order` defaults to `rule_order` in the payload builder

---

## Relation to relegation `playoff` / `wildcard`

| Feature | Moves teams? | Purpose |
|---------|--------------|---------|
| Postseason `entry_config` | Into tournament entries | League playoff bracket |
| `RelegationRule` `playoff` / `wildcard` | **No direct movement from these zone types** | `playoff` has a season-end champion promotion path when a tournament is attached; bare `wildcard` is standings/playoff-field coloring. See [promotion-relegation.md](promotion-relegation.md). |

See [promotion-relegation.md](promotion-relegation.md).

---

## Troubleshooting

| Symptom | Check |
|---------|-------|
| No entries on sim | `entry_config` missing or empty rules |
| Wrong teams invited | `scope_id` points at wrong division |
| Wildcards wrong rank | `after` offset |
| Duplicate teams | Engine dedupes by team id across rules |
| Entries exist but empty bracket | `entry_config` resolved 0 teams — standings empty? |

---

## API creation

```http
POST /api/tournaments
Content-Type: application/json

{ ... payload with entry_config ... }
```

`create_tournament_from_payload` stores `entry_config` only when `type == "postseason"`.
