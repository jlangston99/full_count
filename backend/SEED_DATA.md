# Seeded World Design Guide

The playable universe is **not** edited in SQLite. Competition structure lives in Python (`seed_data.py`), people and places come from OOTP XML exports, and `seed.py` builds the raw DB (`full_count.sqlite3` by default; legacy `ootp_sim.sqlite3` still opens).

> **Canonical copy:** [`docs/seed-data.md`](../docs/seed-data.md) mirrors this file for the docs site. When they diverge, trust the codebase and update both.

---

## At a glance

| Item | Current state |
|------|---------------|
| **Seed profile** | **`commissioner` (default)** — 0 club leagues, nations only (World Cup seed deferred until redesigned for 256). Full 8-league world kept as `TEMPLATE_*`; set `OOTP_SEED_PROFILE=full` to seed it (pytest does this). |
| Top-tier club leagues (template) | **8** — one per `LeagueRegion`, **10 teams each** (80 clubs total) |
| `RELEGATION_RULES` | Empty on eight-league / `full`; Super Test uses `SUPER_TEST_RELEGATION_RULES` |
| Tier-2 / lab club leagues | Super Test Phase 3: NORD/NORD2, ESL2, NABL2, LSAB2 (SIM-389) |
| National cups | Planned (PNC, ENC, WNC, …) — not authored |
| Rosters | 18 players per team; skills capped by **effective** nation quality → `Player.max_pot`. Effective = 89% stored `baseball_quality` + 11% socioeconomic (population + GDP/capita, equal weight) + spillover from higher-quality neighbors in the same league region. Stored quality **seeds at 0** and climbs via offseason auto-adjust (SIM-19) unless “Let AI update BQ” is unchecked. |
| Prestige | Leagues & tournaments: creator-set **1–10**. Drives Elo K-factor and Legacy placement pots. |
| Legacy ranking | National teams: cumulative points from tournament placement pots + light W/L flair (`NationRating.legacy_points`). |
| Starting season | `2000`, phase `offseason`, day `1` (`seed.py`) |
| Active tournaments | None on commissioner start (WC deferred). Template/full profile has playoffs, GAC, regionals, WBC (WC gated out of TEMPLATE until redesign). |

Rebuild after any change to `seed_data.py`, geography, or logos:

```powershell
.\.venv\Scripts\python -m backend.seed
# Full authored universe instead:
# $env:OOTP_SEED_PROFILE="full"; .\.venv\Scripts\python -m backend.seed
```

This deletes the raw root DB (`full_count.sqlite3` / legacy `ootp_sim.sqlite3`) and recreates the world. Stop the backend first if the DB is locked.

---

## How the pieces fit

```text
seed_data.py          geography.xml + names.xml
     │                         │
     │  league.region          │  nations, ethnicities, name pools
     │  team.country ──────────┼──► nation name (or alias) → name generation
     │                         │
     └──────────► seed.py ─────┴──► full_count.sqlite3 (or legacy ootp_sim.sqlite3)
                      │
                      ├── League / Team / Player rows
                      ├── Nations table (all nations from geography.xml)
                      ├── Schedules + calendar rows
                      ├── Rosters (18 slots per team)
                      └── Sample tournaments (WBC, GAC, postseason)
```

| Layer | File | Role |
|-------|------|------|
| **Competition design** | [`seed_data.py`](seed_data.py) | Leagues, structure, teams, schedules, relegation rules |
| **People & places** | [`data/geography.xml`](../data/geography.xml) | Nations, ethnicities, states, cities |
| **Name pools** | [`data/names.xml`](../data/names.xml) | First/last names keyed by ethnicity ID |
| **Custom regions (CSV)** | [`data/csv/regions.csv`](../data/csv/regions.csv), [`region_nations.csv`](../data/csv/region_nations.csv) | 8-region nation groupings — IDs in CSV; **country names listed in [Nations by region](#nations-by-region)** |
| **Derived CSVs** | [`data/csv/nations.csv`](../data/csv/nations.csv), etc. | Exported from `geography.xml` via `XML2CSV.py` |
| **Season snapshot** | [`seed.py`](seed.py) | Calendar, phase windows, tournaments, world start date |
| **Art** | [`static/logos/`](../static/logos/) | Optional league/team PNGs — see [`docs/logos.md`](../docs/logos.md) |

---

## Quick checklist

1. Match `team.country` to a geography nation name (or a supported alias).
2. Assign each league a `LeagueRegion` for its competitive geography.
3. Define `subleagues` and divisions; every team must land in a valid slot.
4. Add `RELEGATION_RULES` when tier-2 leagues exist.
5. Drop PNGs under `static/logos/` (re-seed to write `logo_path`).
6. Run `python -m backend.seed`.
7. Confirm `/leagues` and `/standings` in the app.

---

## `seed_data.py`

### Exports

| Export | Purpose |
|--------|---------|
| `team(...)` | Helper returning one team dict (`name, nick_name, abbreviation, country, subleague="Main", division="Main", city=None`) |
| `LEAGUE_SPECS` | List of every league to create |
| `RELEGATION_RULES` | Promotion/relegation links (empty on `full`; Super Test uses `SUPER_TEST_RELEGATION_RULES`) |

Required imports at the top of the file:

```python
from backend.enums import LeagueLevel, LeagueRegion, LeagueType
```

Use enum members in specs — they serialize to their string values (e.g. `LeagueRegion.PACIFIC` → `"Pacific"`).

### `team()` helper

```python
team(name, nick_name, abbreviation, country, subleague="Main", division="Main")
```

| Argument | Meaning |
|----------|---------|
| `name` | City or franchise name (national teams often use the country name) |
| `nick_name` | Club nickname; `""` is allowed (national sides, or clubs without a nickname) |
| `abbreviation` | Short code, unique within the league |
| `country` | Nation name for roster name generation — see [Country names](#country-names) |
| `subleague` | Key in the league's `subleagues` dict |
| `division` | Division under that subleague |

Logos and brand colors are **not** set in the spec. They are resolved from `static/logos/` at seed time.

### Current leagues (all filled)

Each league uses `LeagueType.CLUB`, `LeagueLevel.TOP`, `uses_dh: True`, and `total_games: 100`.

| Abbr | League | Region | Subleague | Divisions | Teams |
|------|--------|--------|-----------|-----------|-------|
| PBL | Pacific Baseball League | Pacific | PBL | Archipelago, Peninsula | 10 |
| TAL | The Asia League | Eastern Asia | TAL | North, South | 10 |
| ESL | European Super League | Europe | ESL | East, West | 10 |
| ABC | African Baseball Confederation | Africa | ABC | Desert, Safari | 10 |
| BFA | Baseball Federation of Asia | Western Asia | BFA | Ocean, Gulf | 10 |
| NABL | North American Baseball League | Anglo America | NABL | East, West | 10 |
| CCAA | Caribbean Central American Association | Central America & Caribbean | CCAA | Inland, Coastal | 10 |
| LSAB | Liga SudAmericana de Béisbol | South America | LSAB | Andes, Amazon | 10 |

Full rosters are in [`seed_data.py`](seed_data.py). Summary by league:

**PBL — Archipelago:** Sydney (SBS), Auckland (ACK), Manila (MSK), Jakarta (JAK), Port Moresby (PMV)  
**PBL — Peninsula:** Saigon (SAI), Bangkok (BGK), Kuala Lumpur (KUL), Phnom Penh (PPH), Yangon (YNG)

**TAL — North:** Tokyo (TKY), Beijing (BGL), Seoul (SEO), Ulaanbaatar (ULB), Pyongyang (PYG)  
**TAL — South:** Hong Kong (HKK), New Taipei City (NTC), Macau (MCU), Kathmandu (YETI), Lhasa (LHA)

**ESL — East:** Berlin (BER), Moscow (MOS), Warsaw (WAR), Prague (PRG), Athens (ATH)  
**ESL — West:** London (LON), Amsterdam (AMS), Rome (ROM), Paris (PAR), Madrid (MAD)

**ABC — Desert:** Eko (EKO), Cairo (CAI), Tunis (TUN), Accra (ABS), Casablanca (CAS)  
**ABC — Safari:** Johannesburg (JHB), Addis Ababa (AAL), Nairobi (NAR), Kinshasa (KIN), Dar es Salaam (DES)

**BFA — Ocean:** Mumbai (MUM), New Delhi (NDMC), Karachi (KAR), Dhaka (DHK), Tehran (TEH)  
**BFA — Gulf:** Dubai (DUB), Tel Aviv (TEL), Baghdad (BAG), Riyadh (RIY), Doha (DOHA)

**NABL — East:** New York (NYL), Washington (WAS), Toronto (TML), Montreal (MTL), Haudenosaunee (HAU)  
**NABL — West:** Chicago (CBC), Los Angeles (LAA), Seattle (SEA), Vancouver (VSK), Hill Country (HCS)

**CCAA — Inland:** Mexico City (MEX), Monterrey (MTR), Tegucigalpa (TGU), Guatemala City (GCM), Managua (MNG)  
**CCAA — Coastal:** San Jose (SJS), Panama City (PCM), Santo Domingo (SDO), San Juan (SJG), Havana (HAV)

**LSAB — Andes:** Caracas (CAR), Bogotá (BOG), Lima (LGS), Santiago (SNT), Quito (QUI)  
**LSAB — Amazon:** São Paulo (SÃO), Buenos Aires (BAG), Rio de Janeiro (RIO), Asunción (ASU), Montevideo City (MCT)

### Super Test Phase 3 pro/reg labs (`profile=super-test`)

Authored in `PRO_REG_LAB_LEAGUE_SPECS` + `SUPER_TEST_RELEGATION_RULES` (SIM-389). Eight-league / `full` stays 8 Top clubs with empty rules.

| Ladder | Coverage | Structure |
|--------|----------|-----------|
| NORD ↔ NORD2 | S-01 flat + S-05/S-07 | Single subleague/division (abbr names); league-scope `bottom_n`/`top_n` (+ wildcard on promo) |
| ESL ↔ ESL2 | S-02 + S-08 | ESL 2 divisions vs ESL2 3 divisions; division-scoped rules |
| NABL ↔ NABL2 | S-03 | Super Test NABL mutated to 2 subleagues; NABL2 has 1 subleague / 2 divisions |
| LSAB ↔ LSAB2 | S-04 balanced | Matching 2-division Andes/Amazon |

### Planned expansion (still open)

National cups per region (PNC, ENC, …) and remaining regional tier-2 mirrors (PBL2, …) are not required for Phase 3.

---

## `LEAGUE_SPECS[]` reference

One dict per league:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `str` | yes | Display name; used for league logo matching |
| `abbreviation` | `str` | yes | Unique code (`"PBL"`, `"ESL"`) — used in `RELEGATION_RULES` |
| `region` | `LeagueRegion` | yes | Geographic bucket — see [Region values](#region-values) |
| `type` | `LeagueType` | yes | `CLUB` or `NATIONAL` |
| `level` | `LeagueLevel` | yes | `TOP`, `HIGH`, `MEDIUM`, `LOW`, or `NONE` |
| `uses_dh` | `bool` | yes | DH on/off for lineup building |
| `max_teams_per_division` | `int` | yes | Stored metadata (not enforced at seed) |
| `schedule` | `dict` | yes | [Schedule spec](#schedule-spec) |
| `subleagues` | `dict[str, list[str]]` | yes | Subleague name → division names |
| `teams` | `list[dict]` | yes | From `team()` |

**Example:**

```python
{
    "name": "Pacific Baseball League",
    "abbreviation": "PBL",
    "region": LeagueRegion.PACIFIC,
    "type": LeagueType.CLUB,
    "level": LeagueLevel.TOP,
    "uses_dh": True,
    "max_teams_per_division": 5,
    "schedule": {"config_type": "total_games", "total_games": 100},
    "subleagues": {"PBL": ["Archipelago", "Peninsula"]},
    "teams": [
        team("Sydney", "Blue Sox", "SBS", "Australia", "PBL", "Archipelago"),
        # ...
    ],
}
```

### Region values

Defined in [`enums.py`](enums.py) as `LeagueRegion`. Stored on the league row and used as fallback when `team.country` is missing or unknown.

| Enum member | Stored value |
|-------------|--------------|
| `PACIFIC` | `"Pacific"` |
| `EASTERN_ASIA` | `"Eastern Asia"` |
| `EUROPE` | `"Europe"` |
| `AFRICA` | `"Africa"` |
| `WESTERN_ASIA` | `"Western Asia"` |
| `ANGLO_AMERICA` | `"Anglo America"` |
| `CENTRAL_AMERICA_AND_CARIBBEAN` | `"Central America & Caribbean"` |
| `SOUTH_AMERICA` | `"South America"` |
| `WORLD` | `"World"` |

> **Name-generation note:** `names_parser.py` still maps legacy OOTP region codes (`NAMER`, `EURO`, `ASIA`, …) for continent-level fallback. Until `region_nations.csv` is wired in, set `team.country` explicitly for correct roster names.

### Schedule spec

**Mode A — `total_games`**

```python
"schedule": {"config_type": "total_games", "total_games": 100}
```

**Mode B — `by_opponent_class`**

```python
"schedule": {
    "config_type": "by_opponent_class",
    "games_vs_division": 14,
    "games_vs_same_subleague": 8,
    "games_vs_other_subleague": 4,
}
```

Optional `total_games` is a season max: class counts become minimums and the generator ratio-fills toward the max (omit `total_games` for exact class counts).

Omitted opponent-class fields default to `0` at schedule generation.

### Subleagues and divisions

```python
"subleagues": {
    "PBL": ["Archipelago", "Peninsula"],
}
```

Every team's `(subleague, division)` must exist in this map. Division names only need to be unique within a subleague.

### `RELEGATION_RULES[]`

Eight-league / `full` keeps `TEMPLATE_RELEGATION_RULES` empty. Super Test seeds `SUPER_TEST_RELEGATION_RULES` (SIM-389). Each rule links leagues by **abbreviation**:

```python
{
    "from_league": "ESL",
    "from_subleague": "ESL",
    "from_division": "East",
    "to_league": "ESL2",
    "to_subleague": "ESL2",
    "to_division": "Central",
    "spots": 1,
    "rule_type": "bottom_n",  # bottom_n | top_n | playoff | wildcard | manual
    # "league_scope": True,  # omit from_division → whole-league standings
    # "include_wildcard": True, "wildcard_spots": 1,
}
```

| `rule_type` | Season-end behavior |
|-------------|---------------------|
| `bottom_n`, `top_n` | Applied automatically when rules exist |
| `wildcard` | Standings zones / playoff-field coloring (no move) |
| `playoff` | Champion moves when `tournament_id` set; otherwise warning / zones |
| `manual` | Reserved; not auto-applied |

Typical pattern: bottom teams from the top league drop to tier 2; top teams from tier 2 promote. `start_season` optionally delays zones and season-end moves; standings surfaces show **— P** / **— R** suffixes for active zones (SIM-453 / SIM-476). See [`docs/promotion-relegation.md`](../docs/promotion-relegation.md).

---

## Geography and names

### `geography.xml`

OOTP world file at [`data/geography.xml`](../data/geography.xml). The seed pipeline reads it for nations and name generation (`backend/names_parser.py`).

```text
<WORLD>
  <ETHNICITIES>           … ethnicity IDs + demographic weights
  <CONTINENTS>
    <CONTINENT>           … OOTP continent (Africa, Asia, Europe, …)
      <NATIONS>
        <NATION>          … country
          <ETHN_PCTS>     … ethnicity mix for name generation
          <STATES> / <CITIES>  … geographic detail (not used by sim yet)
  <REGIONS>               … OOTP legacy groupings (not your custom 8 regions)
```

| XML element | Used by sim? | Purpose |
|-------------|--------------|---------|
| `ETHNICITY` | Yes | Links to `names.xml` name pools |
| `NATION` | Yes | Country list, ethnicity weights for roster names |
| `STATE` / `CITY` | No (yet) | Available for future birthplace / city features |
| OOTP `<REGIONS>` | No | Legacy OOTP groupings inside the XML |

**Nation attributes that matter for seeding:**

| Attribute | Meaning |
|-----------|---------|
| `name` | **What `team.country` should match** (after alias resolution) |
| `abbr` | Short code (USA, JPN, …) |
| `etid` | Primary ethnicity ID |
| `bbqual` | OOTP baseball quality 0–5 — **ignored at seed**; all nations start at 0 |
| `ETHN_PCTS` | Weighted ethnicity mix for generated player names |

Custom nations (e.g. Tibet, First Nations) can be added to `geography.xml`; re-run seed so `create_nations()` picks them up.

### Derived CSV files

After editing geography, from repo root:

```powershell
python XML2CSV.py
```

| CSV | Contents |
|-----|----------|
| `nations.csv` | All nations + OOTP `continent_id` |
| `states.csv`, `cities.csv` | Full geographic hierarchy |
| `second_nations.csv` | Primary nation source id → optional secondary nation + independent pct |
| `city_second_nations.csv` | City source id → optional secondary nation + pct (narrow birthplace rules) |
| `ethnicities.csv` | Ethnicity ID → name |
| `nation_ethnicities.csv` | Nation → ethnicity % |
| `regions.csv` | Your 8 custom regions (ids 1–8) |
| `region_nations.csv` | `region_id` → `nation_id` only — **join with `nations.csv` for names** (lists below) |

The sim does **not** load `region_nations.csv` yet. Use the nation lists below when authoring national cups or checking which countries belong to each `LeagueRegion`.

### Nations by region

Source: `region_nations.csv` joined to `nations.csv`. Each nation appears exactly once. Use these strings verbatim in `team.country` for national teams, or when picking eligible nations for a regional competition.

#### Pacific (37 nations)

American Samoa, Australia, Brunei, Cambodia, Cook Islands, East Timor, Fiji, Guam, Hawai'i, Indonesia, Kiribati, Laos, Malaysia, Marshall Islands, Micronesia, Myanmar, Māori, Nauru, New Caledonia, New Zealand, Niue, Northern Marianas, Palau, Papua New Guinea, Philippines, Rapa Nui, Samoa, Singapore, Solomon Islands, Tahiti & French Polynesia, Thailand, Tokelau, Tonga, Tuvalu, Vanuatu, Vietnam, Wallis & Futuna

#### Eastern Asia (10 nations)

China, Hong Kong, Japan, Macau, Mongolia, Nepal, North Korea, South Korea, Chinese Taipei, Tibet

#### Europe (59 nations)

Albania, Andorra, Austria, Belarus, Belgium, Bosnia & Herzegovina, Bulgaria, Catalonia, Croatia, Cyprus, Czechia, Denmark, England, Estonia, Faroe Islands, Finland, France, Germany, Gibraltar, Greece, Guernsey, Hungary, Iceland, Ireland, Isle of Man, Italy, Jersey, Kosovo, Latvia, Liechtenstein, Lithuania, Luxembourg, Malta, Moldova, Monaco, Montenegro, North Macedonia, Northern Ireland, Norway, Poland, Portugal, Romania, Russia, San Marino, Scotland, Serbia, Slovakia, Slovenia, Spain, Svalbard, Sweden, Switzerland, The Netherlands, Transnistria, Türkiye, Ukraine, Vatican City, Wales, Åland

#### Africa (61 nations)

Algeria, Angola, Azores, Botswana, Burkina Faso, Burundi, Bénin, Cameroon, Cape Verde, Central African Republic, Chad, Comoros, Congo, Côte d'Ivoire, DR Congo, Djibouti, Egypt, Equatorial Guinea, Eritrea, Eswatini, Ethiopia, Gabon, Gambia, Ghana, Guinea, Guinea-Bissau, Kenya, Lesotho, Liberia, Libya, Madagascar, Madeira, Malawi, Mali, Mauritania, Mauritius, Mayotte, Morocco, Mozambique, Namibia, Niger, Nigeria, Rwanda, Réunion, Senegal, Seychelles, Sierra Leone, Somalia, South Africa, South Sudan, St. Helena, Sudan, São Tomé & Principe, Tanzania, Togo, Tunisia, Uganda, Western Sahara, Zambia, Zanzibar, Zimbabwe

#### Western Asia (31 nations)

Afghanistan, Armenia, Azerbaijan, Bahrain, Bangladesh, Bhutan, Georgia, India, Iran, Iraq, Israel, Jordan, Kazakhstan, Kuwait, Kyrgyzstan, Kurdistan, Lebanon, Maldives, Oman, Pakistan, Palestine, Qatar, Saudi Arabia, Somaliland, Sri Lanka, Syria, Tajikistan, Turkmenistan, United Arab Emirates, Uzbekistan, Yemen

#### Anglo America (4 nations)

Canada, First Nations, Greenland, USA

#### Central America & Caribbean (42 nations)

Anguilla, Antigua & Barbuda, Aruba, Bahamas, Barbados, Belize, Bermuda, Bonaire, British Virgin Islands, Cayman Islands, Costa Rica, Cuba, Curaçao, Dominica, Dominican Republic, El Salvador, Grenada, Guadeloupe, Guatemala, Guyana, Haiti, Honduras, Jamaica, Martinique, Mexico, Montserrat, Nicaragua, Panama, Puerto Rico, Saba, Saint-Barthélemy, Saint-Martin, Saint-Pierre & Miquelon, Sint Eustatius, Sint Maarten, St. Kitts & Nevis, St. Lucia, St. Vincent & The Grenadines, Suriname, Trinidad & Tobago, Turks & Caicos, US Virgin Islands

#### South America (12 nations)

Argentina, Bolivia, Brazil, Chile, Colombia, Ecuador, Falkland Islands, French Guiana, Paraguay, Peru, Uruguay, Venezuela

### `team.country` rules

`team.country` must match a nation in `geography.xml` / `nations.csv`, or a supported alias in `names_parser._resolve_nation`.

**Canonical rules:**

| Rule | Detail |
|------|--------|
| **USA** | Always `"USA"` — not `"United States"` or `"US"` |
| **No UK** | No `"United Kingdom"`. Use `"England"`, `"Scotland"`, `"Wales"`, or `"Northern Ireland"` |
| **Chinese Taipei** | Use `"Chinese Taipei"` in `team.country` — `"Taiwan"` still resolves to the same nation in geography |
| **Netherlands** | Canonical name is `"The Netherlands"`; `"Netherlands"` and `"Holland"` alias correctly |
| **Korea** | `"Korea"` alias resolves to **South Korea** only |
| **DR Congo** | Use `"DR Congo"` — not `"Democratic Republic of the Congo"` |

**Accepted aliases:**

| Write this | Resolves to |
|------------|-------------|
| United States, US, U.S.A. | USA |
| Chinese Taipei | Taiwan |
| Netherlands, Holland | The Netherlands |
| Czech Republic | Czechia |
| Ivory Coast | Côte d'Ivoire |
| Turkey | Türkiye |
| Burma | Myanmar |
| UK, United Kingdom | England |

If `country` does not match any nation (and no alias applies), name generation falls back to a random nation in the league's `region`.

**Authoring notes (not typos):**

| Field | Example | Notes |
|-------|---------|-------|
| `name` | `"Saigon"` | Historical city name; `country` is still `"Vietnam"` |
| `nick_name` | `"Sunkings"` | Team nickname (Sun Kings), not geography |
| `nick_name` | `""` | Allowed when a club has no nickname |

---

## Logos

PNG assets live under `static/logos/{teams,nations,leagues,tournaments}/`; per-event trophy art lives under `static/logos/trophies/`. Filename patterns, variant types (`main`, `small`, `insig`, `wordmark`, `alt`, `throwback`, plus `_home` / `_away` tags), color parsing, and the `backend/team_profile.py` trophy-slug resolver are documented in [`docs/logos.md`](../docs/logos.md).

Logo folder changes are picked up without a backend restart; empty `logo_path` values auto-heal. Re-seed only when intentionally rewriting seed-time `logo_path` / `color_primary` / `color_secondary` in a raw database.

---

## `seed.py` (season layer)

Constants and logic **not** in `seed_data.py`:

| Constant | Value / purpose |
|----------|-----------------|
| `CURRENT_SEASON` | `2000` — starting season year |
| `CURRENT_DATE` | `2000-01-01` — world starts at epoch date |
| `PHASE_WINDOWS` | Calendar phases from offseason through GAC |
| `ROSTER_POSITIONS` | Fixed 18-slot shape: 9 position players + 5 SP + 3 RP + CL |

On seed, the world starts in **offseason, day 1**. League schedules are generated; sample tournaments (WBC, league playoffs, GAC) are created in `create_tournaments()`.

Tournament definitions are **not** in `seed_data.py` yet — they live in `seed.py` and related modules (`postseason_seed.py`, etc.).

---

## CSV import (alternative to Python)

The Create League page and `POST /api/leagues/import-csv` accept the same schema as the Python specs, in four blank-line-separated sections. Use the new region strings (`Pacific`, `Eastern Asia`, …) in the header row.

See [`docs/create-league.md`](../docs/create-league.md) for the UI workflow and [`docs/promotion-relegation.md`](../docs/promotion-relegation.md) for CSV section 4 (relegation rules).

---

## Related enums

Other enums used by the sim (defined in [`enums.py`](enums.py)):

| Enum | Values |
|------|--------|
| `LeagueType` | `Club`, `National` |
| `LeagueLevel` | `Top`, `High`, `Medium`, `Low`, `None` |
| `ScheduleConfigType` | `total_games`, `by_opponent_class` |
| `RelegationRuleType` | `bottom_n`, `top_n`, `playoff`, `wildcard`, `manual` |
| `SeasonPhase` | `offseason`, `intl_phase_i` … `gac` |
