# FULL COUNT

**FULL COUNT** is a baseball universe simulator inspired by Out of the Park Baseball. Manage leagues across eight geographic regions, sim games in the background, and browse standings, box scores, calendars, and tournaments through a data-heavy management UI.

> Shipping product name is **FULL COUNT**. Package names use `full-count` / `full-count-frontend` (SIM-491). Keep OOTP references that describe imported Out of the Park data files. Env vars accept `FULL_COUNT_*` (preferred) or legacy `OOTP_*`.

## Stack

| Layer | Technology |
|-------|------------|
| Backend | Python 3.13, FastAPI, SQLAlchemy, SQLite |
| Frontend | React 19, Vite, Tailwind CSS 4 |
| World data | OOTP-style `data/geography.xml` and `data/names.xml` |
| Competition design | Python [`backend/seed_data.py`](backend/seed_data.py) (work in progress) |

## First-time setup

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
cd frontend
npm install
cd ..
```

Place OOTP XML exports in `data/` if they are not already there:

```text
data/geography.xml
data/names.xml
```

Drop team and league PNGs into:

```text
static/logos/teams/
static/logos/leagues/
```

See [Logos](#logos) below and [`backend/SEED_DATA.md`](backend/SEED_DATA.md) for naming rules.

Build the SQLite world (required before first run):

```powershell
.\.venv\Scripts\python -m backend.seed
```

On a fresh database this creates nations, leagues/teams (for the active seed profile), rosters, schedules, and sample calendar data. If the database is already seeded, the CLI runs repair rather than wiping it; use the full-reset steps in [docs/dev-setup.md](docs/dev-setup.md) for an intentional raw-DB rebuild. The default `commissioner` profile is nations-only; set `$env:OOTP_SEED_PROFILE="full"` for the eight-league world.

## Development

**Recommended: run the sim in Windows Terminal + PowerShell** (supervisor hotkeys R/B/L/Q work there; Cursor/VS Code integrated terminals often mute them). From any shell, including Cursor's:

```powershell
.\scripts\open-dev-wt.ps1                      # new Windows Terminal window running start-dev.ps1
.\scripts\open-dev-wt.ps1 -SkipFrontendBuild   # extra args are forwarded to start-dev.ps1
.\scripts\open-dev-wt.ps1 -Restart             # same, but runs restart-dev.ps1
```

The helper confirms the new window actually started (prints `OK: ...` or a failure message with fallbacks such as `-Conhost`), and refuses if a supervisor is already running unless you pass `-Force`. If `wt.exe` is missing it prints an install hint. Windows Terminal is optional: Cursor or any PowerShell still works by running `start-dev.ps1` directly (keys may not bind in Cursor; use `restart-dev.ps1` there).

**One-command start / restart (Windows)** — kills leftover listeners on ports 8000/5173 and `ootp-*` jobs, then launches backend + Vite (run directly in the current terminal):

```powershell
.\scripts\start-dev.ps1
# Faster relaunch when dist/ is already built (skip the npm build step):
.\scripts\start-dev.ps1 -SkipFrontendBuild
# Full restart anytime (same cleanup + relaunch):
.\scripts\restart-dev.ps1
```

Open **[http://127.0.0.1:5173](http://127.0.0.1:5173)** (or [http://localhost:5173](http://localhost:5173)). Supervisor keys while that window is focused: **R** restart both, **B** backend only, **L** logs, **Q** quit.

### Edit the frontend (hot reload)

This is the local **code + HMR** loop — not an in-game drag-and-drop / WYSIWYG layout builder.

1. Start the stack with `.\scripts\start-dev.ps1` (above).
2. Open [http://127.0.0.1:5173](http://127.0.0.1:5173) in the browser (or Cursor Simple Browser).
3. Edit files under `frontend/src/` (pages, components, CSS, theme). Save — Vite hot-reloads; no full rebuild needed for UI tweaks.
4. Keep the backend running so `/api` and logos work (see below).

| What you want to change | Start here |
|-------------------------|------------|
| App shell / routes / sidebar chrome | `frontend/src/App.jsx`, `frontend/src/components/Sidebar.jsx` |
| A screen | `frontend/src/pages/…` |
| Shared panels / tables / authoring kit | `frontend/src/components/…` |
| Colors, themes, tokens | `frontend/src/index.css`, `frontend/src/lib/skins.js` |

Longer runbook: [`docs/frontend-edit-loop.md`](docs/frontend-edit-loop.md) and [`frontend/README.md`](frontend/README.md).

Or run **both** processes manually:

**Terminal 1 — API (port 8000)**

```powershell
.\.venv\Scripts\python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 2 — UI (port 5173)**

```powershell
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Vite proxies **`/api`** and **`/static`** to the backend on port 8000. Use the in-app **Fullscreen** control for a chrome-free play surface, or optionally install the tab as an Edge/Chrome app (browser → Install / Open as app) for a more program-like window.

**Logos load from the backend, not from the React app.** In dev, the UI fetches images from `http://127.0.0.1:8000/static/logos/...` (or via the Vite `/static` proxy). If you only start the frontend, or the backend is on a different port, logos will show as colored initials.

Optional env vars in `frontend/.env.local`:

```text
VITE_API_BASE_URL=http://127.0.0.1:8000
VITE_STATIC_ORIGIN=http://127.0.0.1:8000
```

After adding PNGs or editing `seed_data.py`, re-seed (backend must be stopped if the DB file is locked):

```powershell
.\.venv\Scripts\python -m backend.seed
```

## Logos

Logos are **not** stored in the database as blobs. PNG files live on disk; seeding writes a `logo_path` URL and parses brand colors when possible.

| Folder | Purpose |
|--------|---------|
| `static/logos/teams/` | Club team marks |
| `static/logos/nations/` | National-team / country marks |
| `static/logos/leagues/` | League marks |
| `static/logos/tournaments/` | Tournament event marks |
| `static/logos/trophies/` | Trophy-case art, resolved per event by `backend/team_profile.py` |

Served by FastAPI at `/static/logos/...`.

**Logo types** — every team needs a **main** file (`<team>_<nick>_<hex>_<hex>.png`). Optional: `_small`, `_insig`, `_wordmark` (or `_wm`), `_alt` (or `_secondary`), `_throwback` (or `_tb`). Add `_home` or `_away` on any of those (`sydney_blue_sox_wordmark_away.png`) or on the main mark (`sydney_blue_sox_home.png`). The UI uses `small`/`insig` in compact table cells and `main` in larger views. `alt`, `throwback`, `home`, and `away` show on the team page and are not used as table fallbacks. Logos render on transparent backgrounds.

Example files:

```text
static/logos/teams/sydney_blue_sox_0e2443_5CB1E3.png
static/logos/teams/tokyo_shoguns_insig.png
static/logos/teams/tokyo_shoguns_small.png
```

Example league file:

```text
static/logos/leagues/pacific_baseball_league_pbl_D70916_000000.png
```

After adding or renaming PNGs, hard-refresh: logo folder listings invalidate on changes, and empty stored `logo_path` values auto-heal on the next API read. Re-seed only if you intentionally need seed-time brand colors rewritten into a raw database.

If logos still show initials instead of art, check:

1. PNG is in the correct flat folder (no subfolders).
2. Filename contains the team **city** and **nickname** (or league/tournament **name** / **abbreviation**), case-insensitive.
3. You hard-refreshed and the backend can see the folder; no restart is needed for new files.
4. Backend is running — the UI loads logos from `/static`, not from the React app bundle.

Trophy files use a different resolver (`backend/team_profile.py`), keyed by normalized event name; see [docs/logos.md](docs/logos.md#trophy-filenames).

Full authoring reference: [`backend/SEED_DATA.md`](backend/SEED_DATA.md).

## World design

The playable universe is defined in code, not by editing SQLite directly.

| File | Role |
|------|------|
| [`backend/seed_data.py`](backend/seed_data.py) | Leagues, divisions, teams, schedules, relegation rules (**WIP**) |
| [`backend/seed.py`](backend/seed.py) | Season year (`2000`), calendar phases, roster generation, sample tournaments |
| [`data/geography.xml`](data/geography.xml) | Nations, ethnicities — source of truth for `team.country` |
| [`data/names.xml`](data/names.xml) | Name pools by ethnicity |
| [`data/csv/region_nations.csv`](data/csv/region_nations.csv) | Custom eight-region nation groupings (authoring reference) |

Starting season year is **2000**. All nations begin at **baseball quality 0** and improve through simulation.

Seed profiles matter: the default `commissioner` profile starts with nations only (0 club leagues). `OOTP_SEED_PROFILE=full` creates all 8 top-tier club leagues / 80 teams, while `super-test` adds the pro/rel, playoff, GAC, and international test matrix. Built-in `.sim` templates select these profiles when a new world is created.

Country naming notes (see SEED_DATA.md for full list):

- Use **`USA`**, not “United States”.
- No **`United Kingdom`** — use England, Scotland, Wales, or Northern Ireland.
- **`Korea`** means South Korea only.
- **`Ivory Coast`**, **`Turkey`**, and **`Czech Republic`** in seed data resolve to **Côte d'Ivoire**, **Türkiye**, and **Czechia**.

## Tests

```powershell
.\.venv\Scripts\pytest
```

## Production build

```powershell
cd frontend
npm run build
cd ..
.\.venv\Scripts\python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Serve the built UI from `frontend/dist` via your own static hosting or extend `backend/main.py` to mount it.

## Project layout

```text
backend/           FastAPI app, sim engine, seed pipeline
frontend/          React UI
data/              geography.xml, names.xml, CSV exports
static/logos/      Team, nation, league, tournament, and trophy PNG assets
saves/             Managed .sim worlds (gitignored)
templates/         Built-in and user .sim templates
full_count.sqlite3 Default raw SQLite path for new installs (gitignored); existing `ootp_sim.sqlite3` still opens
```

## Related docs

- [`backend/SEED_DATA.md`](backend/SEED_DATA.md) — full seed authoring guide, region nation lists, league roster tables
- [`data/README.md`](data/README.md) — where to place OOTP XML files
- [`docs/README.md`](docs/README.md) — full docs index with current/revised/deferred status
- [`docs/bq-ladder.md`](docs/bq-ladder.md) — custom-only BQ milestone ladder (SIM-488)
