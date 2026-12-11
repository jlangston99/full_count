# Create Tournament

Authoring guide for `/create-tournament` (`frontend/src/pages/CreateTournament.jsx`).

Define tournament metadata, multi-stage flow, and optional downstream berths. Submit via form (`POST /api/tournaments`) or CSV import (`POST /api/tournaments/import-csv`).

---

## Page sections

| # | Section ID | Label | In UI? |
|---|------------|-------|--------|
| 1 | `tournament-info` | Tournament Info | Yes |
| 2 | `tournament-entry-rules` | League Entrants | Postseason only — top N / wildcard rules + seeding |
| 3 | `tournament-stages` | Stages | Yes |
| 4 | `tournament-qualifiers` | Downstream Berths | Yes |
| 5 | `tournament-import` | CSV Import | Yes |

Draft autosaves to `localStorage` key `full-count-authoring:create-tournament` (legacy `ootp-authoring:create-tournament` still loads).

---

## Three concepts (do not mix up)

| Concept | Configured where | Purpose |
|---------|------------------|---------|
| **Entrants** | Club / National Entrants section (postseason `entry_config`), pool `team_ids` at sim, or qualifier assembly | Who plays **in** this tournament |
| **Stage advancement** | Inside each stage | Teams moving between stages **in this event** |
| **Downstream berths** | Downstream Berths section | Slots awarded **to other tournaments** when this finishes |

Full explanation: [qualifiers-and-berths.md](qualifiers-and-berths.md).

---

## Tournament Info

| Field | Required | Notes |
|-------|----------|-------|
| Tournament Name | Yes | Display name |
| Tournament Type | Yes | Form values: `international`, `postseason_i`, `postseason_ii`, `gac`, `league_cup`. API legacy `postseason` normalizes to `postseason_i`. |
| Season | Yes | Calendar year e.g. `2026` |
| Phase | Yes | `preseason`, `regular_season`, `postseason`, `offseason` (plus calendar-specific ids used by seeded events, e.g. `postseason_i`, `gac`) |
| Prestige | No | Integer **1–10**; fallback `5`, with known events receiving seeded defaults. Scales Elo K-factor and Legacy placement pot. |
| League | Required for club `postseason_i` / legacy `postseason` | Associates with `league_id`; `postseason_ii` may be club/berth-driven instead |
| Status | No | `upcoming`, `active`, `complete` — new events usually `upcoming` |
| Logo Path | No | e.g. `logos/tournaments/wbc.png` — auto-resolve if blank |
| Recurring + interval | Conditional | If recurring on, `recurrence_years` required |
| Age band | No | Blank, `u18`, or `u21`. There is no U15 option. U18/U21 require national teams. |

### Youth events (U18 and U21)

Age is the player's age on **31 December of the tournament season** (the offseason of that year), from `birth_date`. The cutoff includes that age: U18 is ages 15–18 and U21 is ages 15–21. The floor is 15. A youth template on the form fills a national event you can still edit.

Rosters auto-pick the top amateurs for each invited nation (birth nation, or a secondary nation when heritage is set, under the same national-team switch / year-lock rules as senior teams). The commissioner can edit a roster before sim. A strong performance adds a small `draft_stock_modifier` (MVP +0.10, strong line +0.05, capped at +0.15 for the event).

### Type behavior

| Type | `league_id` | `entry_config` | Entrant resolution |
|------|-------------|----------------|------------------|
| `international` | — | — | `team_ids` in pool config at sim, or qualifier assembly |
| `postseason_i` (legacy `postseason`) | Required | Optional JSON | `assemble_postseason_entries()` from standings — see [postseason-invites.md](postseason-invites.md) |
| `postseason_ii` | Optional for club/berth-driven events | Usually inbound qualifier berths | Qualifier assembly / event-specific berth recipes |
| `gac` | Forced to `Global Assembly of Champions`; berths-only | Ignored for seeded shape | Inbound berths |
| `league_cup` | — | — | Sim-time assignment |

---

## Stages

Stages run in **list order**. `stage_number` is derived from position (1 = first).

### Stage fields

| Field | Required | Notes |
|-------|----------|-------|
| Stage name | Yes | Human label |
| Format | Yes | See formats below |
| Status | No | `pending`, `active`, `complete` |
| Config JSON | Yes (valid JSON) | `{}` allowed; format-specific keys drive sim |
| Groups | Pool play only | Names must match `config.groups` |
| Advancement rules | Multi-stage events | `top_n`, `winner`, `series_winner` |
| Current bracket round | Resume only | Round 1 = opening round (most teams) |

### Stage formats

| Format | Sim support | Config doc |
|--------|-------------|------------|
| `pool_play` | Yes | [tournament-config-json.md](tournament-config-json.md#pool_play) |
| `swiss_pool_race` | Yes | Fixed group/race rounds via the group engine |
| `swiss` | Yes | Fixed rounds; [tournament-config-json.md](tournament-config-json.md#swiss) |
| `single_elim` | Yes | [tournament-config-json.md](tournament-config-json.md#single_elim--double_elim) |
| `double_elim` | Yes | Same + bracket loss tracking |
| `triple_elim` | Yes | Multi-elim bracket, three losses to eliminate |
| `best_of_series` | Yes (first matchup) | [tournament-config-json.md](tournament-config-json.md#best_of_series) |

`round_robin` is a **legacy** format that the sim still accepts through the pool engine, but the form authors `pool_play` instead; schema migration rewrites old `round_robin` stages to `pool_play`.

### Stage advancement rules

Move teams **within this tournament** between stages.

| Field | Required | Example |
|-------|----------|---------|
| `from_group` | For `top_n` | `Group A` — exact match |
| `qualifier_type` | Yes | Common form values `top_n`, `rank_n`, `winner`, `series_winner`, `round_winners`, `race_qualified` |
| `spots` | Yes | How many teams |
| `to_stage` | Yes | Destination stage **number** (1-based index in list) |
| `to_group` | No | Target group name in later stage |

**Common mistake:** `to_stage` is position in your stage list, not an arbitrary ID. Adding/removing stages requires updating all `to_stage` references.

---

## Downstream Berths

Each row creates a `QualifierSpot` where **this tournament is the source**.

### Target tournament dropdown (data-driven)

The UI loads existing tournaments from `GET /api/tournaments`, filtered by the season you entered.

| Option | `target_tournament_id` | When to use |
|--------|------------------------|-------------|
| Existing tournament | numeric id | Target already in DB (e.g. Global Assembly of Champions) |
| **Tournament to be created** | `null` (`__pending__` in UI) | Destination not authored yet, same `target_season` |

> GAC is no longer hard-coded in the authoring UI — pick any target tournament from the dropdown. The sim assembles entries when the target exists (`assemble_tournament_from_qualifiers`).

### Berth row fields

| Field | Required (if row started) |
|-------|---------------------------|
| Target tournament | Yes |
| Berth type | Yes |
| Spots | Yes |
| Notes | No — authoring only, shown on Qualifier Berths page |

### Supported berth types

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

Teams resolve after source event completes, or manually when `user_assigned`.

---

## JSON payload example

```json
{
  "name": "World Club Championship",
  "type": "international",
  "season": 2026,
  "phase": "postseason",
  "logo_path": null,
  "status": "upcoming",
  "is_recurring": false,
  "stages": [
    {
      "stage_number": 1,
      "name": "Group Stage",
      "format": "pool_play",
      "status": "pending",
      "config": {
        "groups": [{ "name": "Group A" }, { "name": "Group B" }],
        "games_per_pair": 1
      },
      "groups": [{ "name": "Group A" }, { "name": "Group B" }],
      "advancement_rules": [
        {
          "from_group": "Group A",
          "qualifier_type": "top_n",
          "spots": 2,
          "to_stage": 2,
          "to_group": null
        }
      ]
    },
    {
      "stage_number": 2,
      "name": "Championship",
      "format": "single_elim",
      "status": "pending",
      "config": {
        "team_count": 8,
        "seeded": true,
        "rounds": [
          { "round": 1, "games": 3 },
          { "round": 2, "games": 5 },
          { "round": 3, "games": 7 }
        ]
      },
      "groups": [],
      "advancement_rules": []
    }
  ],
  "qualifier_spots": [
    {
      "target_tournament_id": 2,
      "target_season": 2026,
      "qualifier_type": "tournament_winner",
      "spots": 1,
      "notes": "Champion earns automatic berth in target tournament."
    }
  ]
}
```

Postseason example with `entry_config` (also configurable in **League Entrants**):

```json
{
  "name": "PBL Playoffs",
  "type": "postseason",
  "season": 2000,
  "phase": "playoffs",
  "league_id": 1,
  "entry_config": {
    "rules": [
      {
        "scope": "division",
        "scope_id": 3,
        "selection": "top_n",
        "spots": 2,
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
  },
  "stages": [ ... ]
}
```

See [postseason-invites.md](postseason-invites.md) for `entry_config` field reference. With `"seeding": { "order": "league_standing" }`, all invited teams are re-seeded by overall league record (wildcards can rank above weaker division winners).

---

## CSV import

Four sections separated by blank lines.

### Section 1 — Tournament header

```csv
tournament_name,type,season,phase,is_recurring,recurrence_years,league_id,entry_config_json
World Club Championship,international,2026,postseason,false,,,
```

Optional columns:

- `league_id` — required for `postseason`
- `entry_config_json` — escaped JSON string for postseason entrants

### Section 2 — Stages

```csv
stage_number,stage_name,format,config_json
1,Group Stage,pool_play,"{\"groups\":[{\"name\":\"Group A\"},{\"name\":\"Group B\"}],\"games_per_pair\":1}"
2,Championship,single_elim,"{\"team_count\":8,\"seeded\":true,\"rounds\":[{\"round\":1,\"games\":3},{\"round\":2,\"games\":5},{\"round\":3,\"games\":7}]}"
```

`config_json` must be valid JSON inside the CSV cell — escape inner quotes.

### Section 3 — Stage advancement (optional)

```csv
stage,from_group,qualifier_type,spots,to_stage,to_group
1,Group A,top_n,2,2,
```

### Section 4 — Downstream berths (optional)

```csv
target_tournament_id,target_season,qualifier_type,spots,notes
,2026,tournament_winner,1,WBC champion berth
```

Empty `target_tournament_id` = pending destination (same season).

### Full CSV template

```csv
tournament_name,type,season,phase,is_recurring,recurrence_years
World Club Championship,international,2026,postseason,false,

stage_number,stage_name,format,config_json
1,Group Stage,pool_play,"{\"groups\":[{\"name\":\"Group A\"},{\"name\":\"Group B\"}],\"games_per_pair\":1}"
2,Championship,single_elim,"{\"team_count\":8,\"seeded\":true,\"rounds\":[{\"round\":1,\"games\":3},{\"round\":2,\"games\":5},{\"round\":3,\"games\":7}]}"

stage,from_group,qualifier_type,spots,to_stage,to_group
1,Group A,top_n,1,2,

target_tournament_id,target_season,qualifier_type,spots,notes
2,2026,tournament_winner,1,WBC champion earns GAC berth
```

---

## Client-side config validation

For `single_elim` / `double_elim`, the form validates:

- `rounds` must be array of `{ round, games }` with odd `games` ≥ 3
- `matchups_by_round` keys = positive round numbers, values = odd game counts
- `default_games` must be `1` or odd best-of length

---

## Seeded sample tournaments

`backend/seed.py` → `create_tournaments()` creates:

| Tournament | Phase | Notes |
|------------|-------|-------|
| World Baseball Classic | `intl_phase_ii` | Pool play + single elim with escalating best-of |
| Global Assembly of Champions | `gac` | 16-team single elim |
| QualifierSpot | WBC → GAC | `tournament_winner`, 1 spot |

---

## After creation

- Tournament hub: `/tournaments`
- Detail: `/tournaments/{id}`
- Outbound berths: `/tournaments/{id}/qualifiers`
- Inbound berths: `GET /api/tournaments/{id}/inbound-qualifiers`
- Sim one stage: `POST /api/tournaments/{id}/sim-stage`
- Trophy art: team/nation/player trophy cases resolve named files from `static/logos/trophies/` by event slug; see [logos.md](logos.md#trophy-filenames)

---

## Suggested workflow

1. **Tournament Info** — name, type, season, phase
2. **Stages** — one per sim phase; pool play needs groups + config
3. **Stage advancement** — link stage 1 → stage 2 when needed
4. **Downstream berths** — optional; pick target from dropdown
5. **Who enters?** — set Club / National Entrants for league or national events; otherwise use pool `team_ids` / qualifier assembly. See [qualifiers-and-berths.md](qualifiers-and-berths.md)
6. Fix validation errors in red banner; watch JSON preview
