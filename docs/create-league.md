# Create League

Authoring guide for `/create-league` (`frontend/src/pages/CreateLeague.jsx`).

Build league identity, division structure, schedule rules, optional playoffs, promotion/relegation links, and team roster. Submit via form (`POST /api/leagues`) or CSV import (`POST /api/leagues/import-csv`).

> **Promo / Rel is in the form UI** (section `league-relegation`). CSV section 4 and JSON `relegation_rules` still work. See [promotion-relegation.md](promotion-relegation.md).

---

## Page sections

| # | Section ID | Label | Required |
|---|------------|-------|----------|
| 1 | `league-basic` | Basic Info | Name, abbreviation, region |
| 2 | `league-structure` | Structure | ≥1 subleague, ≥1 division each (names optional when only one) |
| 3 | `league-schedule` | Schedule | Mode-specific game counts |
| 4 | `league-playoffs` | Playoffs | Optional postseason tournament |
| 5 | `league-relegation` | Promo / Rel | Optional cross-league rules (target league must exist) |
| 6 | `league-teams` | Teams | ≥1 complete team row |
| 7 | `league-import` | CSV Import | Optional bulk path |

Draft autosaves to `localStorage` key `full-count-authoring:create-league` (legacy `ootp-authoring:create-league` still loads).

---

## Basic Info

| Field | Required | Maps to | Notes |
|-------|----------|---------|-------|
| League Name | Yes | `name` | Display name |
| Abbreviation | Yes | `abbreviation` | Short code; used in relegation CSV targets |
| Region | Yes | `region` | **Catalog** — world-map region from `LeagueRegion` **or** a nation name for single-country leagues. Same list as `GET /api/regions` (`kind`: `region` \| `country`). Not free text. |
| Level | No | `level` | Display tier label; default `"1"` |
| Logo Path | No | `logo_path` | Auto-resolved from name/abbr if blank |
| Primary / Secondary Color | No | `color_primary`, `color_secondary` | Hex e.g. `#0f172a` |
| Use designated hitter | No | `uses_dh` | Default `true` |

**Not in the form (intentionally):**

| Field | Behavior |
|-------|----------|
| League type | Hardcoded `Club` (major club league); legacy `"major"` in CSV/JSON normalizes to `Club`. |
| Prestige | Omitted from the Create form; backend resolves known league defaults (1–10), fallback `5`. |
| Max teams / division | Not a Create-form control; the DB stores a metadata default of `8` if omitted and does not enforce it during authoring. |

---

## Structure

Subleagues contain divisions. Team placement dropdowns mirror this section.

```text
Subleague "(league abbreviation when blank)"
  ├── Division "East"
  └── Division "West"
```

**Rules:**

- At least one subleague with one division
- **Names optional** when there is only one subleague and/or only one division (blank → league **abbreviation**; never invents `Main`)
- Names **required** once you add a second subleague or a second division in a subleague
- Cannot remove last subleague or last division in a subleague
- Rename divisions **before** assigning teams — changing subleague resets division to first in that subleague

**Common mistake:** Adding teams before defining divisions places them in the first subleague/division.

---

## Schedule

Two modes — fill **only** the active mode's fields.

### Mode A: `total_games`

Each team plays this many games total.

```json
{
  "config_type": "total_games",
  "total_games": 162
}
```

### Mode B: `by_opponent_class`

Per-opponent-class game counts (all three required when selected). Optional `total_games` softens this into a hybrid:

| Field | Meaning |
|-------|---------|
| `games_vs_division` | Games vs teams in same division (exact, or **minimum** when `total_games` is set) |
| `games_vs_same_subleague` | Games vs other divisions, same subleague (exact / minimum) |
| `games_vs_other_subleague` | Games vs other subleagues (exact / minimum) |
| `total_games` | Optional season **max** per team. Omit for exact class counts. |

**Exact (no total):**

```json
{
  "config_type": "by_opponent_class",
  "games_vs_division": 14,
  "games_vs_same_subleague": 8,
  "games_vs_other_subleague": 4
}
```

**Hybrid max (total set):** class counts are floors; remaining capacity is filled by preserving min ratios (integer steps, division-first) then polishing vDiv → vSL → vOL, never above the max.

```json
{
  "config_type": "by_opponent_class",
  "total_games": 100,
  "games_vs_division": 10,
  "games_vs_same_subleague": 5,
  "games_vs_other_subleague": 0
}
```

Schedule generation algorithm: [simulation.md](simulation.md#league-schedule-generation).

---

## Playoffs

Optional panel. When enabled, create-league also creates a recurring **Postseason I** tournament (same `entry_config` + `single_elim` shape as seeded league playoffs / Create Tournament). See [postseason-invites.md](postseason-invites.md).

| UI control | Payload | Notes |
|------------|---------|-------|
| Add league playoffs | `playoff.enabled` | Off by default |
| Who advances | `playoff.mode` | `top_n` or `division_winners_wildcards` |
| Field size (top N) | `playoff.top_n` | `2`, `4`, or `8` |
| Wildcard spots | `playoff.wildcard_spots` | Added to one winner per division; total field must be 2/4/8 |
| Series length | `playoff.series_length` | Best of 1 / 3 / 5 / 7 (games per bracket round) |
| Avoid divisional matchups | `playoff.avoid_divisional_matchups` | Optional bracket flag |
| Seeding order | `playoff.seeding_order` | `winners_first` (default) or `league_standing` (wildcards may seed above winners by record) |

Example `playoff` object on `POST /api/leagues`:

```json
"playoff": {
  "enabled": true,
  "mode": "division_winners_wildcards",
  "wildcard_spots": 2,
  "series_length": 7,
  "avoid_divisional_matchups": true,
  "seeding_order": "league_standing"
}
```

---

## Teams

A "started" row is any row with text in name, nickname, abbreviation, country, logo, or colors. Started rows **must** be complete.

| Field | Required (if row started) |
|-------|---------------------------|
| Team Name | Yes |
| Nickname | Yes |
| Abbreviation | Yes |
| Country | Yes |
| Subleague + Division | Yes — must match Structure |
| Logo / colors | No |

**Country** must match a nation in `geography.xml` / `nations.csv` for correct name generation at seed. See [seed-data.md](seed-data.md#teamcountry--geography).

---

## JSON payload example

Full payload sent to `POST /api/leagues`:

```json
{
  "name": "Global Diamond League",
  "abbreviation": "GDL",
  "region": "Europe",
  "type": "Club",
  "level": "1",
  "logo_path": null,
  "color_primary": "#0f172a",
  "color_secondary": "#22d3ee",
  "uses_dh": true,
  "schedule": {
    "config_type": "total_games",
    "total_games": 162
  },
  "subleagues": [
    {
      "name": "Main",
      "divisions": [
        { "name": "East" },
        { "name": "West" }
      ]
    }
  ],
  "teams": [
    {
      "name": "Mexico City",
      "nick_name": "Aztecs",
      "abbreviation": "MEX",
      "country": "Mexico",
      "subleague": "Main",
      "division": "East",
      "logo_path": null,
      "color_primary": null,
      "color_secondary": null
    }
  ],
  "playoff": {
    "enabled": true,
    "mode": "division_winners_wildcards",
    "wildcard_spots": 2,
    "series_length": 7
  }
}
```

Optional `relegation_rules` array (also authored in the Promo / Rel form section and on Edit League):

```json
"relegation_rules": [
  {
    "from_subleague": "Main",
    "from_division": "East",
    "to_league_name": "European Super League 2",
    "to_subleague": "Main",
    "to_division": "Main",
    "spots": 2,
    "rule_type": "bottom_n",
    "include_wildcard": false
  }
]
```

Playoff rules may set `create_tournament: true` or `tournament_id`. See [promotion-relegation.md](promotion-relegation.md).

---

## CSV import

Four sections separated by **blank lines**.

### Section 1 — League header (one row)

```csv
league_name,abbreviation,region,type,level,uses_dh,schedule_type,total_games,games_vs_div,games_vs_subleague,games_vs_other
Global Diamond League,GDL,Europe,Club,1,true,total_games,162,,,
```

| Column | Notes |
|--------|-------|
| `region` | World-map region or nation name from `GET /api/regions` |
| `type` | `Club` preferred; `major` also accepted → stored as `Club` |
| `uses_dh` | `true` / `false` |
| `schedule_type` | `total_games` or `by_opponent_class` |
| Opponent-class columns | Required when `schedule_type=by_opponent_class` |

Playoffs are **not** created from CSV yet — use the form Playoffs section or Create Tournament afterward.

### Section 2 — Structure (one row per division)

```csv
subleague_name,division_name
Main,East
Main,West
```

### Section 3 — Teams (one row per team)

```csv
team_name,nick_name,abbreviation,subleague,division,country,logo_file,color1,color2
Mexico City,Aztecs,MEX,Main,East,Mexico,,0f172a,f59e0b
```

| Column | Notes |
|--------|-------|
| `logo_file` | Optional path fragment |
| `color1`, `color2` | Hex **without** `#` — API adds prefix |

### Section 4 — Relegation (optional)

```csv
relegation_from_division,relegation_to_league,relegation_to_division,spots,rule_type
Main|East,European Super League 2,Main,2,bottom_n
Main|East,European Super League,Main,2,top_n
```

| Column | Format |
|--------|--------|
| `relegation_from_division` | `Subleague|Division` |
| `relegation_to_league` | Target league **name** — must already exist for cross-league rules |
| `rule_type` | `bottom_n`, `top_n`, `playoff`, `wildcard` (`manual` is reserved by the model but not a normal authoring choice) |

> `playoff` can create/attach a tournament (season-end promotes the champion). `wildcard` colors standings and expands playoff field size when enabled on a rule. See [promotion-relegation.md](promotion-relegation.md).

### Full CSV template (copy-paste)

```csv
league_name,abbreviation,region,type,level,uses_dh,schedule_type,total_games,games_vs_div,games_vs_subleague,games_vs_other
Global Diamond League,GDL,Europe,Club,1,true,total_games,162,,,

subleague_name,division_name
Main,East
Main,West

team_name,nick_name,abbreviation,subleague,division,country,logo_file,color1,color2
Mexico City,Aztecs,MEX,Main,East,Mexico,,0f172a,f59e0b
Los Angeles,Stars,LAS,Main,West,USA,,1e3a5f,eab308

relegation_from_division,relegation_to_league,relegation_to_division,spots,rule_type
Main|East,European Super League 2,Main,2,bottom_n
```

**Import replaces the form** — paste the full payload each time; no merge with fields above.

---

## Validation errors

| Message | Fix |
|---------|-----|
| Complete league name, abbreviation, and region | Fill Basic Info |
| Region must be a world-map region… or a nation name… | Pick a catalog region or country |
| Name every subleague when you have more than one… | Structure section |
| Name every division when a subleague has more than one… | Structure section |
| Set a total game count or switch schedule mode | `total_games` mode needs a number |
| Fill division/subleague/other-subleague counts | `by_opponent_class` mode |
| Playoff field size / series length errors | Adjust Playoffs section |
| Add at least one team | Teams section |
| Each started team row needs name, nickname, abbreviation, country | Complete or clear partial rows |

---

## After creation

- League appears at `/leagues` and `GET /api/leagues`
- If playoffs were enabled, a recurring Postseason I tournament is created for the current season
- Relegation rules viewable at `GET /api/leagues/{id}/relegation-rules`
- Standings zones at `GET /api/leagues/{id}/standings` (when rules exist); active promotion/relegation zones also drive the **— P** / **— R** club-name suffixes (see [promotion-relegation.md](promotion-relegation.md))
- Schedule **is** auto-generated on API create when the league has ≥2 teams (same generator as seed / year rollover). Editing teams or structure in the offseason also rebuilds the current season’s remaining scheduled games so new clubs are included. In later phases the repair path schedules new clubs into the next season rather than inventing completed-season games.

---

## Suggested workflow

1. **Basic Info** — identity + region or country + DH
2. **Structure** — subleagues/divisions first
3. **Schedule** — pick mode, fill active fields only
4. **Playoffs** — optional who-advances + series length
5. **Teams** — complete rows, assign divisions
6. **Relegation** — Promo / Rel form section, Edit League, CSV §4, or JSON `relegation_rules`
7. Watch **League Payload Preview** sidebar — empty rows are omitted

CSV section 4 does not expose every JSON rule field. Use the form or JSON when you need `start_season`, reciprocal rules, `tournament_id`, wildcard companions, or `league_scope`.
