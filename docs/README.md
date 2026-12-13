# FULL COUNT — Documentation

Comprehensive reference for developing, authoring, and operating **FULL COUNT**. These docs are synthesized from the live codebase (`CreateLeague.jsx`, `CreateTournament.jsx`, `AuthoringKit.jsx`, backend routers, sim engine, and `backend/SEED_DATA.md`).

> **Accuracy rule:** Features marked **WIP**, **not implemented**, or **backend-only** are called out explicitly. Do not assume behavior that is not in code.

> **Naming:** Shipping product name is **FULL COUNT** (UI chrome, titles, `backend/config.py` `app_name`). Repo/package rename is SIM-491. Keep “OOTP” where it refers to imported Out of the Park data files.

---

## Quick links

| Doc | Status | What it covers |
|-----|--------|----------------|
| [CODE-READING-GUIDE.md](CODE-READING-GUIDE.md) | **Revised** | **Start here if you don't code** — folder map, glossary, how to read FILE GUIDE comments in source |
| [dev-setup.md](dev-setup.md) | **Revised** | Python/Node setup, dev servers, OneDrive pitfalls, DB reset |
| [frontend-edit-loop.md](frontend-edit-loop.md) | **Current** | **Edit the UI locally** — `start-dev`, HMR, where layout lives (not WYSIWYG) |
| [wysiwyg-page-builder.md](wysiwyg-page-builder.md) | **Deferred / concept** | **SIM-422** Deferred epic concept / A/C for an in-product WYSIWYG builder (no product build yet) |
| [seed-data.md](seed-data.md) | **Current** | Pointer to canonical [`backend/SEED_DATA.md`](../backend/SEED_DATA.md) |
| [create-league.md](create-league.md) | **Revised** | Create League UI, JSON payload, CSV import |
| [create-tournament.md](create-tournament.md) | **Revised** | Create Tournament UI, stages, CSV import |
| [tournament-config-json.md](tournament-config-json.md) | **Revised** | Stage `config` JSON per format (pool play, Swiss, brackets, best-of) |
| [qualifiers-and-berths.md](qualifiers-and-berths.md) | **Revised** | Three concepts: entries vs advancement vs downstream berths |
| [postseason-invites.md](postseason-invites.md) | **Revised** | `entry_config` for league postseason tournaments |
| [free-agency.md](free-agency.md) | **Current** | **SIM-515 / SIM-557** Offer model, soccer-market signing order, star (overall 70+) prestige/Culture weights, offer/payroll API, read-only FA/Player/Team UI |
| [promotion-relegation.md](promotion-relegation.md) | **Revised** | CSV section 4, rule types, `start_season`, standings suffixes, season-end processing |
| [logos.md](logos.md) | **Revised** | `static/logos/{teams,nations,leagues,tournaments,trophies}` naming and resolution |
| [logo-library-audit.md](logo-library-audit.md) | **Revised** | Point-in-time audit of the OneDrive source archive vs the naming spec (snapshot, not a live report) |
| [logo-dedupe-reviewer.md](logo-dedupe-reviewer.md) | **Current** | Local app for reviewing duplicate logos and queueing renames/moves/deletes |
| [simulation.md](simulation.md) | **Revised** | Calendar phases, bulk mode, schedule generation, performance, reset behavior |
| [sim-performance-baseline.md](sim-performance-baseline.md) | **Current** | **SIM-548** Disposable-save sim / postseason / offseason performance gate |
| [scoring-calibration.md](scoring-calibration.md) | **Revised** | **SIM-469** League scoring layers, acceptance band, and calibration benchmark |
| [bq-ladder.md](bq-ladder.md) | **Current** | **SIM-488** Custom-only BQ milestone ladder; no built-in/premade pack |
| [super-test-play-guide.md](super-test-play-guide.md) | **Current** | **SIM-393** Short play-while-test companion (≤5 seasons) for Super Test |
| [super-test-coverage.md](super-test-coverage.md) | **Revised** | **SIM-386–393** Super Test coverage inventory + 5-season scripts + Create wizard tooltip spots (§F) |
| [api-reference.md](api-reference.md) | **Revised** | Key REST endpoints |
| [UX_ROADMAP.md](UX_ROADMAP.md) | **Deferred / concept** | Historical UX validation snapshot + future ideas; not a live feature checklist |

“Current” means audited against the code without substantive edits; “revised” means corrected in the SIM-483 docs pass. Deferred / concept pages stay available as guides for future work but do not describe shipped behavior.

---

## Project layout

```text
backend/                 FastAPI app, SQLAlchemy models, sim engine, seed pipeline
  seed_data.py           Competition design (leagues, teams, schedules) + seed profiles
  seed.py                Season snapshot, calendar, sample tournaments, rosters
  SEED_DATA.md           Canonical seed authoring guide (docs/seed-data.md points here)
  sim/                   Game engine, calendar, schedule, tournaments, relegation
frontend/                React 19 + Vite + Tailwind 4
  src/pages/             CreateLeague, CreateTournament, Leaderboards, GAC Qualifiers, …
data/                    geography.xml, names.xml, CSV exports
static/logos/            PNG assets (teams, nations, leagues, tournaments, trophies)
scripts/start-dev.ps1    One-command dev server launcher (PowerShell jobs)
scripts/restart-dev.ps1  Full kill+relaunch of backend + frontend
scripts/open-dev-wt.ps1  Open Windows Terminal running start-dev (recommended; SIM-434)
scripts/play.ps1         Build/launch the built app without the dev supervisor
saves/                   Active .sim worlds (generated, gitignored)
templates/               Built-in and user .sim templates
full_count.sqlite3       Default raw SQLite path (gitignored); legacy `ootp_sim.sqlite3` still opens
```

---

## Stack

| Layer | Technology |
|-------|------------|
| Backend | Python 3.13+, FastAPI, SQLAlchemy 2, SQLite (WAL mode) |
| Frontend | React 19, Vite, Tailwind CSS 4 |
| World data | OOTP `data/geography.xml`, `data/names.xml` |
| Competition design | Python `backend/seed_data.py` |

---

## Authoring surfaces

| Surface | Route | API |
|---------|-------|-----|
| Create League | `/create-league` | `POST /api/leagues`, `POST /api/leagues/import-csv` |
| Create Tournament | `/create-tournament` | `POST /api/tournaments`, `POST /api/tournaments/import-csv` |
| Qualifier Berths (season view) | `/gac-qualifiers` | `GET /api/gac/qualifiers/{season}` |
| Per-tournament qualifiers | `/tournaments/:id/qualifiers` | `GET /api/tournaments/{id}/qualifiers` |
| Leaderboards | `/leaderboards` | `GET /api/leaderboards/batting`, `GET /api/leaderboards/pitching` |

Both authoring pages autosave drafts to `localStorage` every 500ms and show a live JSON payload preview.

---

## World state at a glance

| Constant | Value | Source |
|----------|-------|--------|
| Starting season | `2000` | `backend/seed.py` → `CURRENT_SEASON` |
| Starting phase | `offseason` (day 1) | Seeded `CurrentSeasonState` |
| Default CLI seed profile | `commissioner` — nations only, 0 club leagues | `backend/seed_data.py`; override with `OOTP_SEED_PROFILE` |
| Filled club leagues | 8 leagues / 80 teams only in `full` / `eight-league` (and as the base of `super-test`) | `seed_data.py` profiles; pytest uses `full` |
| `RELEGATION_RULES` | Empty on `full`; Super Test has lab rules | `top_n` / `bottom_n` movement works when rules exist |
| Sample tournaments | Profile-dependent: `full` has cups/playoffs/WBC/GAC; `super-test` adds labs + youth; `commissioner` has none yet | `seed_data.py` + `seed.py` → `create_tournaments()` |

---

## Three qualifier concepts (read this first)

Confusing these three is the most common authoring mistake. Full detail: [qualifiers-and-berths.md](qualifiers-and-berths.md).

1. **Tournament entrants** — Who plays *in* this tournament. Resolved at sim time (`team_ids` in pool config, `entry_config` for postseason, qualifier assembly for GAC).
2. **Stage advancement rules** — How teams move between stages *inside* the same tournament (e.g. top 2 per pool → knockout).
3. **Downstream berths** — Slots this tournament awards in *other* tournaments when it finishes (e.g. WBC champion → GAC berth).

---

## WIP / known gaps

| Area | Status |
|------|--------|
| `RELEGATION_RULES` in seed | Empty on `full`; Super Test authors lab ladders. Commissioner-created worlds start without clubs. |
| `region_nations.csv` | Not loaded by sim yet — authoring reference only |
| `round_robin` stage format | Wired in the sim through the pool engine (legacy stages migrate to `pool_play`); the Create Tournament form authors `pool_play`, `swiss`, `swiss_pool_race`, brackets, and best-of rather than raw `round_robin` |
| `RelegationRuleType.playoff` | Season-end champion promotion when `tournament_id` is set; without one it warns |
| `RelegationRuleType.manual` / `wildcard` | `wildcard` colors standings / playoff fields; `manual` is reserved. Neither moves clubs directly |
| Team/league/player PATCH edit | Implemented (see API reference) |
| `POST /api/sim/reset-world` | Destructively re-seeds the active `.sim` from its source template (requires save/confirm if dirty), back to season 2000, offseason day 1 |
| Season year advancement | Rolls forward after GAC completes; `prepare_new_season()` rebuilds schedules |
| BQ milestone ladder | **Custom rows only** after SIM-488 — no built-in/premade pack; see [bq-ladder.md](bq-ladder.md) |
| Standings promotion/relegation marks | **— P / — R** appear alongside **— X / — WC** (em-dash suffixes, team color) and respect `start_season`; see [promotion-relegation.md](promotion-relegation.md) |

---

## Related source docs

- [`backend/SEED_DATA.md`](../backend/SEED_DATA.md) — canonical seed authoring ([seed-data.md](seed-data.md) points here)
- [`README.md`](../README.md) — short project overview
- [`frontend/README.md`](../frontend/README.md) — short frontend edit loop
- [`scripts/logo_review/`](../scripts/logo_review/) — implementation of the logo dedupe reviewer
- FastAPI interactive docs — http://127.0.0.1:8000/docs when backend is running
