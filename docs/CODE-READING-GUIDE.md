# How to Read This Codebase (No Programming Experience Required)

This guide explains how this baseball simulation project is organized and how to read the comments we added throughout the source code. You do **not** need to run anything to read along — open the files in any text editor and follow the comments from top to bottom.

---

## What this project does (in one paragraph)

This is **FULL COUNT**, a baseball world simulator inspired by Out of the Park Baseball (OOTP). It stores leagues, teams, players, schedules, and tournaments in a database, simulates games day-by-day, and shows results in a web browser. Think of it as two cooperating programs:

1. **Backend (Python)** — the "brain": stores data, runs simulations, answers questions via HTTP APIs.
2. **Frontend (React)** — the "face": screens, buttons, tables, and charts you click in the browser.

They talk over the network: the frontend asks the backend for data (for example, "show me the standings") and the backend sends back JSON (structured text).

---

## Folder map (where to look first)

| Folder / file | Plain-English role |
|---------------|-------------------|
| `backend/main.py` | Turns the backend on; wires all API routes together |
| `backend/models.py` | Defines every database table (teams, players, games, …) |
| `backend/database.py` | Opens the SQLite database file |
| `backend/config.py` | Settings like folder paths |
| `backend/seed.py` | Creates the starting 2000 season world on first launch |
| `backend/seed_data.py` | Authoring file: which leagues and teams exist |
| `backend/sim/` | Simulation engine (calendar, schedules, game results, tournaments) |
| `backend/routers/` | One file per API area (leagues, teams, sim, …) |
| `frontend/src/main.jsx` | Starts the web app in the browser |
| `frontend/src/App.jsx` | Page layout, navigation, simulation buttons |
| `frontend/src/pages/` | Full screens (Home, Standings, Teams, …) |
| `frontend/src/components/` | Reusable UI pieces (tables, charts, sidebars) |
| `frontend/src/lib/` | Shared helper logic (API calls, formatting) |
| `data/` | Geography and name data imported from OOTP XML/CSV |
| `static/logos/` | Team, nation, league, tournament, and trophy images (trophy art resolved by `backend/team_profile.py`) |
| `docs/` | Human-written guides (this file, API reference, etc.) |
| `tests/` | Automated checks that behavior stays correct (optional reading) |

---

## How comments are written in the code

Every source file now begins with a **FILE GUIDE** block. It answers:

- **What** the file is responsible for
- **Who uses it** (which other parts of the app depend on it)
- **Key ideas** a non-programmer should know before reading further

Inside files you will also see:

| Comment style | Meaning |
|---------------|---------|
| `# --- Section name ---` or `// --- Section name ---` | A group of related code |
| Docstring / block comment on a function | What that function does and why it exists |
| `# Plain:` or `// Plain:` | One-line explanation in everyday language |
| `# Example:` | Concrete scenario to make abstract rules tangible |

**Reading order tip:** Start at the FILE GUIDE, skim section headers, then read function docstrings. Only dive into individual lines when you need exact detail.

---

## Programming words translated

| Term | Everyday meaning |
|------|------------------|
| **Variable** | A named box that holds a value (e.g. `season = 2000`) |
| **Function** | A named recipe: inputs → steps → output |
| **Class** | A blueprint for a type of record (e.g. a `Team` row in the database) |
| **API / endpoint** | A URL the frontend calls, like `/api/teams/5` |
| **Router** | Groups related endpoints (all team URLs in one file) |
| **JSON** | Text format for structured data `{ "name": "Yankees", "wins": 90 }` |
| **Component** | A reusable piece of UI (button, table, sidebar) |
| **Hook** (`useState`, `useEffect`) | React mechanism for memory and reacting to changes |
| **Props** | Settings passed into a component from its parent |
| **State** | Data that can change and causes the screen to update |
| **SQLite** | A single-file database stored as `full_count.sqlite3` (legacy `ootp_sim.sqlite3` still opens) |
| **Sim / simulation** | Fast-forwarding the calendar and generating game outcomes |

---

## End-to-end example: viewing standings

1. You open **Standings** in the browser → React loads `frontend/src/pages/Standings.jsx`.
2. That page calls `frontend/src/lib/api.js` → `GET /api/stats/standings?...`
3. FastAPI receives the request in `backend/routers/stats.py`.
4. The router reads teams and games from tables defined in `backend/models.py`.
5. Numbers are formatted and sent back as JSON.
6. The page renders tables using components like `StandingsGroupView.jsx`.

Comments in each of those files walk through the same path in more detail.

---

## End-to-end example: simulating the next event

1. You click **Next Event** in the header → `App.jsx` → `handleSim` → `SimMenu.jsx`.
2. Frontend `POST`s to `/api/sim/next-event` (see `backend/routers/sim.py`).
3. The calendar (`backend/sim/calendar.py`) + engine (`backend/sim/engine.py`) advance one logical event — league day, tournament step, or offseason work.
4. Response JSON describes what happened; `SimNotice` shows a summary banner.
5. Pages refresh affected JSON caches (targeted invalidation in `frontend/src/lib/api.js`).

### Bulk / background jobs

1. **Bulk Sim** posts to `/api/sim/to-season-milestone` (or advance-days / full-season).
2. By default the API enqueues a `SimulationJob` and returns `{ async: true, job }`.
3. `App.jsx` polls `/api/sim/jobs/active` for progress; cancel hits `/api/sim/jobs/{id}/cancel`.
4. On API restart, stale jobs are recovered as failed so a new sim can start (`backend/sim/jobs.py`, `backend/main.py`).
5. Tests force in-process runs with `OOTP_SIM_SYNC=1`.

---

## Suggested reading paths

### "I want to understand the whole app"
1. `docs/README.md` (feature overview)
2. `backend/main.py` → `frontend/src/App.jsx`
3. `backend/models.py` (data model)
4. `backend/sim/engine.py` (simulation loop)
5. Any page in `frontend/src/pages/` you care about

### "I only care about leagues and schedules"
1. `backend/seed_data.py` + `backend/SEED_DATA.md` (see `docs/seed-data.md` pointer)
2. `backend/sim/schedule.py`, `backend/sim/league_calendar.py`
3. `frontend/src/pages/Leagues.jsx`, `LeagueDetail.jsx`

### "I only care about tournaments"
1. `docs/create-tournament.md`, `docs/tournament-config-json.md`
2. `backend/sim/tournament_engine.py`
3. `frontend/src/pages/Tournament.jsx`, `CreateTournament.jsx`

### "I only care about the UI look and layout"
1. `frontend/src/App.jsx` (shell)
2. `frontend/src/components/Sidebar.jsx`
3. Individual page + component files (each has a FILE GUIDE)

---

## Files intentionally light on comments

- **Generated / vendor folders** — e.g. `node_modules`, build output; not part of the app logic.
- **Data files** (`data/csv`, `data/*.xml`) — raw content, documented in `backend/SEED_DATA.md`.

## Also documented (supporting code)

- **`tests/`** — each test file has a FILE GUIDE explaining *what behavior* it verifies (useful if you want to know "what is supposed to happen" without reading Python assertion syntax).
- **`scripts/`** — maintenance tools (`start-dev.ps1`, logo rename, geography rebuild) with step-by-step FILE GUIDEs.

---

## Keeping documentation in sync

When code changes, update:

1. The **FILE GUIDE** at the top of the changed file
2. Any **Plain:** comments that no longer match behavior
3. Relevant **`docs/*.md`** guides if user-visible behavior changed

The FILE GUIDE is the first thing a non-programmer should read when opening any source file.
