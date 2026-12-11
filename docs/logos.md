# Logo System

How team, league, and tournament logos are stored, named, resolved, and served.

Logos are **not** database blobs. PNG files live on disk; seeding/API creation writes `logo_path` URLs and parses brand colors when possible.

---

## Folder layout

```text
static/logos/
  teams/         Club team marks
  nations/       National team / country marks
  leagues/       League marks
  tournaments/   Tournament event marks (e.g. WBC, GAC)
  trophies/      Per-event trophy art (`<normalized event name>.png`)
```

Served by FastAPI at:

```text
http://127.0.0.1:8000/static/logos/{folder}/{filename}.png
```

In dev, the React app loads logos from the **backend** origin — not from Vite. If only the frontend runs, you'll see colored initials fallbacks.

---

## Logo variants

Each entity can have multiple PNG variants. The UI picks by context (compact cells prefer `small`/`insig`; hero views prefer `main`).

| Type                                | Filename pattern                                         | When to use                 |
| ----------------------------------- | -------------------------------------------------------- | --------------------------- |
| **main** (required for all objects) | `<team>_<nick>_<hex1>_<hex2>_<hex3?>…`                   | Primary detailed mark       |
| **small**                           | `<team>_<nick>_small`                                    | Tight table rows, chips     |
| **insig**                           | `<team>_<nick>_insig`                                    | Monogram / minimal          |
| **wordmark**                        | `<team>_<nick>_wordmark` or `_wm`                        | Horizontal text lockup      |
| **alt**                             | `<team>_<nick>_alt` (or `_secondary`)                    | Alternate current-era mark  |
| **throwback**                       | `<team>_<nick>_throwback` (or `_tb`)                     | Historical / throwback mark |
| **home** / **away**                 | `<team>_<nick>_home` or suffix a type (`_wordmark_away`) | Venue-specific mark         |

### Nation filenames

National teams resolve from `static/logos/nations/` (not `teams/`). Include the ISO abbreviation like leagues:

```text
Canada_CAN_b90b2e_ffffff.png          ← main (hex pairs set brand colors)
Canada_CAN_small.png
Canada_CAN_insig.png
Canada_CAN_wordmark.png
Canada_CAN_alt.png
Canada_CAN_throwback.png
Canada_CAN_wordmark_away.png
Canada_CAN_home.png
```

Any subset of the variants is valid. Compact UI falls back across `main` / `small` / `insig` / `wordmark` only — `alt`, `throwback`, `home`, and `away` are extra looks shown on the team/nation page, not substitutes in tables. `_home` / `_away` can stand alone (a venue version of the main mark) or suffix another type (`wordmark_away`). If **all** variants are absent, the API sets `logo_missing: true` and the app shows a warning banner.

### League filenames

```text
<League_Name>_<Abbreviation>_<hexPrimary>_<hexSecondary>.png     ← main
<League_Name>_<Abbreviation>_small.png
<League_Name>_<Abbreviation>_insig.png
<League_Name>_<Abbreviation>_wordmark.png
<League_Name>_<Abbreviation>_alt.png
<League_Name>_<Abbreviation>_throwback.png
<League_Name>_<Abbreviation>_wordmark_away.png
<League_Name>_<Abbreviation>_home.png
```

### Tournament filenames

Same matching rules as leagues (`ABBR_MATCH_FOLDERS` includes `tournaments`):

```text
World_Baseball_Classic_WBC_<hex>_<hex>.png
Global_Amateur_Championship_GAC.png
```

### Trophy filenames

Trophy-case art lives in `static/logos/trophies/`. Unlike team/league/tournament marks, these files are resolved by `backend/team_profile.py` (`_trophy_image_slug` / `_trophy_image_path`), **not** by the fuzzy `logo_utils.py` matcher. They are flat PNGs named for a **normalized event slug** and are looked up for both the tournament name and abbreviation.

`_trophy_image_slug` trims the name, strips `™` / `®` **before** Unicode normalization (so `The Euro™` does not become `the_eurotm`), removes accents, converts non-alphanumeric runs to underscores, lowercases, and applies a small alias map. `_trophy_image_path` checks the resulting `static/logos/trophies/<slug>.png` for the name, then abbreviation, then a category fallback. The first existing file wins.

Examples currently on disk:

```text
World Cup                     → world_cup.png
World Baseball Classic / WBC  → world_baseball_classic.png
Global Assembly of Champions / GAC → global_assembly_of_champions.png
Copa América                  → copa_america.png
The Euro™ / The Euro / Euro   → the_euro™.png   (alias + trademark filename)
WorldWide Fight               → worldwide_fight.png
Big XII                       → big_xii.png
Olympics                      → olympics.png
American Cup                  → american_cup.png
African Cup of Nations        → african_cup_of_nations.png
Asian Cup                     → asia_cup.png
Gold Cup                      → gold_cup.png
Asian Club Cup               → asia_club_cup.png
league_table.png              (table-champion category fallback)
league_playoffs.png           (league-playoff category fallback)
```

Notable aliases include `gac`, `wbc`, `world_cup`, `euro` / `the_euro`, `worldwide_fight`, `big_xii`, and `asian_club_cup`. Category fallbacks are `league_table.png`, `league_playoffs.png`, and `global_assembly_of_champions.png`; non-trophy categories ultimately fall back to `league_table.png`. If the file for a brand-new event is missing, the API returns the fallback URL rather than a 404.

Team, nation, and player trophy cases all use this same resolver (`_trophy_image_path`). Adding a named event trophy does **not** require a re-seed; add the flat file under `static/logos/trophies/` with the matching slug and refresh the profile.

---

## Examples

**Team main (colors parsed from filename):**

```text
static/logos/teams/sydney_blue_sox_0e2443_5cb1e3.png
```

**Team variants:**

```text
static/logos/teams/tokyo_shoguns_small.png
static/logos/teams/tokyo_shoguns_insig.png
static/logos/teams/london_rippers_wordmark.png
static/logos/teams/sydney_blue_sox_alt.png
static/logos/teams/sydney_blue_sox_throwback.png
static/logos/teams/sydney_blue_sox_wordmark_away.png
static/logos/teams/sydney_blue_sox_home.png
```

**League:**

```text
static/logos/leagues/pacific_baseball_league_pbl_d70916_000000.png
```

---

## Naming rules

- Use **underscores** instead of spaces
- Matcher is **accent-insensitive** and fuzzy
- **Team files** must include city **and** nickname tokens
- **League/tournament files** must include league name **or** abbreviation as a `_TOKEN_`
- Trailing hex groups on **main** logos, **first to last by importance**: first unique pair → `color_primary` / `color_secondary`; third and fourth unique groups are tertiary / quaternary in the UI. Repeats are skipped. Extra groups past four unique colours are ignored.
- Hex colour groups are **lowercase** (`0e2443`, not `0E2443`). Matching is case-insensitive; lowercase keeps filenames easy to scan and type.
- PNGs should have **transparent backgrounds** — UI does not paint gradient backplates. Exception: a **square full-bleed** mark (equal width and height, art to the edges, like a flag) does not need transparency.

---

## Resolution (`backend/logo_utils.py`)

### At seed / API create

`resolve_logo_path(folder, name, nick_name)`:

1. Scans `static/logos/{folder}/*.png`
2. Fuzzy-matches filename stem to name (+ nickname for teams, abbreviation for leagues)
3. Picks best variant per `VARIANT_PREFERENCE`
4. Returns `(logo_url, primary_hex, secondary_hex)`

### At API read

`resolve_logo_variants()` exposes all found variants as `logo_paths` on team/league payloads.

Logo folder listings are cached for speed but **invalidate when the folder mtime or PNG count changes**, so newly dropped files appear on the next request without a server restart. Empty stored `logo_path` values are auto-healed when a matching file is found.

### Fallback colors

If no hex in filename:

```python
derive_fallback_colors(f"{folder}:{name}:{nick}")
# SHA1-based deterministic colors
```

---

## Authoring overrides

Create League / Create Tournament forms accept optional `logo_path`:

```text
logos/leagues/global-diamond.png
logos/tournaments/world-club-championship.png
```

Stored as-is when provided; otherwise auto-resolve runs.

---

## Workflow after adding PNGs

1. Place files in the correct flat folder (no subfolders): `teams/`, `nations/`, `leagues/`, `tournaments/`, or `trophies/` (trophy slugs; see above)
2. Hard-refresh the browser — the API re-scans logo folders when their contents change (no backend restart required)
3. Empty `logo_path` rows auto-heal on the next API read once a matching file appears
4. Re-seed only if you need seed-time brand colors rewritten into a fresh DB

```powershell
# Optional full reset — not required just to pick up new PNGs
Remove-Item -Force ootp_sim.sqlite3* -ErrorAction SilentlyContinue
.\.venv\Scripts\python -m backend.seed
```

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| Colored initials instead of art | Backend not running; wrong port; file not matched |
| Wrong logo picked | Filename missing city/nick or league abbr token |
| Colors wrong | Check hex suffix on main filename |
| New logo missing after drop | Confirm filename tokens; hard-refresh (restart no longer required) |
| Works in prod build but not dev | Set `VITE_STATIC_ORIGIN=http://127.0.0.1:8000` |

### Checklist

1. PNG in `static/logos/teams/`, `nations/`, `leagues/`, `tournaments/`, or `trophies/`
2. Filename contains identifiable tokens
3. Hard-refresh after dropping files (backend picks up folder changes automatically)
4. Backend serving `/static/logos/...` returns 200

---

## Seeded leagues with logos

PBL, TAL, ESL teams in `SEED_DATA.md` include logo column — many have matching PNGs; missing files show `—` in the reference tables.

---

## API fields

| Entity | Fields |
|--------|--------|
| Team | `logo_path`, `logo_paths` (`main`, `small`, `insig`, `wordmark`, `alt`, `throwback`, plus `_home` / `_away` keys), `logo_missing`, `color_primary`, `color_secondary` |
| League | same |
| Tournament | `logo_path` (variants if files exist), `logo_missing` |
| Trophy case entries | `image_path` (resolved by `backend/team_profile.py`; named event file when present, category fallback otherwise) |

`GET /api/logos/missing` lists every entity with zero logo files on disk (deduped by folder + name).

---

## Related

- [logo-library-audit.md](logo-library-audit.md) — audit of the OneDrive source archive against this spec
- [logo-dedupe-reviewer.md](logo-dedupe-reviewer.md) — tool for reviewing duplicates and fixing names against this spec
- [seed-data.md](seed-data.md) — Logo files section in SEED_DATA
- [dev-setup.md](dev-setup.md) — static origin / dev proxy
- [create-league.md](create-league.md) — per-team `logo_path` override
- [api-reference.md](api-reference.md) — `/static/logos/trophies/...` asset path
