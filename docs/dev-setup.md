# Development Setup

How to install, run, troubleshoot, and reset the local development environment.

---

## Prerequisites

| Requirement | Version / notes |
|-------------|-----------------|
| Python | 3.13+ (`pyproject.toml` requires `>=3.13`) |
| Node.js | LTS recommended (for Vite frontend) |
| PowerShell | Windows — scripts assume PowerShell |
| OOTP data files | `data/geography.xml`, `data/names.xml` |

---

## First-time install

From repository root (`C:\dev\new-ootp-game` or your clone path):

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
cd frontend
npm install
cd ..
```

Place OOTP XML exports in `data/` if missing:

```text
data/geography.xml
data/names.xml
```

Optional: add logo PNGs under `static/logos/teams/` and `static/logos/leagues/` (see [logos.md](logos.md)).

### Build the initial database

```powershell
# Stop any running backend first if the DB file is locked
.\.venv\Scripts\python -m backend.seed
```

CLI seed is a **repair no-op when the database is already seeded** (it runs `repair_database()`), unless code calls `seed_database(force=True)` / `reset_database(...)`. Use **Full reset** below to intentionally wipe and rebuild a raw SQLite file.

The default seed profile is **`commissioner`**: nations only, no club leagues. To build the full eight-league world from the CLI, set `$env:OOTP_SEED_PROFILE="full"` for the command (pytest sets this automatically). Managed `.sim` worlds are normally created/reset through the world templates UI instead; `Empty World`, `Eight League Universe`, and `Super Test Template` map to the `empty`/`full`/`super-test` profiles.

---

## Running the dev stack

**Recommended (SIM-434): Windows Terminal + PowerShell.** From any shell (including Cursor's), open the sim in its own Windows Terminal window so supervisor hotkeys work:

```powershell
.\scripts\open-dev-wt.ps1                      # wt.exe -> start-dev.ps1
.\scripts\open-dev-wt.ps1 -SkipFrontendBuild   # extra args forward to start-dev.ps1
.\scripts\open-dev-wt.ps1 -Restart             # wt.exe -> restart-dev.ps1
.\scripts\open-dev-wt.ps1 -Inline              # no wt; run in this shell
.\scripts\open-dev-wt.ps1 -Conhost             # external plain PowerShell window (no wt.exe)
.\scripts\open-dev-wt.ps1 -Force               # launch even if a supervisor is already running
.\scripts\open-dev-wt.ps1 -DryRun              # print the wt command only
.\scripts\open-dev-wt.ps1 -ProbeKeysOnly       # safe smoke test: new window prints key status, no servers
```

The helper only launches `start-dev.ps1` (still the real supervisor; it never hijacks itself into WT). It **verifies** the launch: the new window (titled `FULL COUNT - start-dev.ps1`, `-w new`, `-NoExit`, cwd = repo root, `pwsh` if installed else `powershell`) writes a handshake file under `logs/`, and the helper prints `OK: Windows Terminal opened ...` or a failure message with fallbacks (exit 1). If the window is not visible, check the taskbar — Windows may open it behind Cursor. If a `start-dev.ps1` supervisor is already running it refuses (exit 2) and tells you to focus that window or pass `-Force`. If `wt.exe` is missing it prints an install hint (`winget install --id Microsoft.WindowsTerminal`) and exits 1. Windows Terminal is optional — Cursor is not required, and `start-dev.ps1` / `restart-dev.ps1` still work run directly from Cursor, plain PowerShell, or scripts (in Cursor the R/B keys may not bind; use `restart-dev.ps1`).

You have **three equivalent workflows**. Pick one.

**Editing the UI?** Use Option A, open http://127.0.0.1:5173, and change files under `frontend/src/` — Vite HMR updates the browser. That is the Phase 1 **code + hot-reload** loop (not a WYSIWYG drag-drop builder). See [frontend-edit-loop.md](frontend-edit-loop.md).

### Option A — `start-dev.ps1` (foreground supervisor)

Recommended launch: `.\scripts\open-dev-wt.ps1` (above). Or run directly in the current terminal:

```powershell
.\scripts\start-dev.ps1
# Skip the initial npm build when frontend/dist is already good (faster FE iteration)
.\scripts\start-dev.ps1 -SkipFrontendBuild
# Opt out of job-exit auto-restart (default is ON, with backoff)
.\scripts\start-dev.ps1 -NoAutoRestart
# Opt out of HTTP health auto-restart (probes still run for status; no kill/restart)
.\scripts\start-dev.ps1 -NoHealthRestart
# Opt in to uvicorn --reload (default OFF — more stable on Windows / large saves)
.\scripts\start-dev.ps1 -Reload
```

What it does:

1. Kills stale listeners on ports **8000** and **5173**, then **waits until those ports are free** (avoids a second uvicorn racing `init_db`)
2. Stops orphaned `uvicorn backend.main:app` / spawn workers and **force-clears** stale `saves/*.schema.lock` on every start / R / B / `restart-dev` path
3. Builds the frontend once (unless `-SkipFrontendBuild`), then starts **backend** (`full-count-backend`) and **frontend** (`full-count-frontend`) as jobs
4. **Stays in the foreground** as a supervisor so you can restart without a new shell
5. **uvicorn without `--reload` by default** (pass `-Reload` only when you need Python hot-reload)
6. **Job-exit auto-restart ON by default** (backoff between restarts; opt out: `-NoAutoRestart`)
7. **HTTP health watch (default ON):** after boot grace (~90s) probes `/api/health` and Vite `:5173`. While a service has **never** answered OK (still starting, up to `-BootWaitSec` ~180s), failures are logged but do **not** count toward kill/restart. After first healthy response, **3 consecutive failures** auto-restart that service. Cap **5**/service/session. Opt out: `-NoHealthRestart`.

Tunables (optional): `-HealthFailThreshold`, `-HealthGraceSec`, `-BootWaitSec`, `-HealthProbeSec`, `-HealthRestartCap`, `-RestartBackoffSec`.

**API boot note:** `bootstrap_world_system` activates the last save with `run_repair=False` (schema migrate still runs via `init_db`). Full legacy `repair_database` on large `v3.sim` can hang startup — **do not** re-enable it on every boot. Prefer an intentional repair:

- **UI:** Settings → **Repair save** (progress + cancel; `POST/GET /api/world/repair`)
- **CLI:** `python scripts/repair_save.py` (same repair, sync with step progress)
- **Power-user boot opt-in only:** env `OOTP_BOOT_REPAIR=1`

Schema migration is automatic on load; full data repair is intentional.

**Keybindings** (focus the supervisor terminal — best in Windows Terminal / external PowerShell):

| Key | Action |
|-----|--------|
| **R** | Restart both backend and frontend |
| **B** | Restart backend only |
| **L** | Flush / print retained job output (+ last health probe status) |
| **Q** | Quit (stop jobs and exit) |

Cursor/VS Code integrated terminals often cannot bind those keys. The supervisor detects that and prints a one-line warning pointing at `.\scripts\restart-dev.ps1` instead of pretending **R**/**B** work.

**Crash log:** On unexpected job exit **or** health-probe failure, the supervisor prints the last stderr lines and writes `logs/dev-last-crash.txt` with **Class** (`process-level` vs `health-probe`), **Cause hint** (e.g. `schema-lock-timeout` → SIM-461), and **last activity / worker context** from the last successful `/api/health` body plus durable `logs/dev-last-activity.json` (SIM-463). Prefer `restart-dev.ps1` / start-dev **without** `-Reload` when investigating mid-sim deaths.

**One-command restart from another terminal** (when keys are unavailable, or the supervisor window is gone):

```powershell
.\scripts\restart-dev.ps1
```

That kills ports 8000/5173, waits for them to free, force-clears `*.schema.lock`, and re-enters the `start-dev.ps1` supervisor. Prefer **R** in an already-running supervisor when that window still accepts keys.

**Stop everything:** press **Q**, or:

```powershell
Get-Job -Name 'ootp-*' | Stop-Job; Get-Job -Name 'ootp-*' | Remove-Job
```

> Browser **Reload** does **not** restart the API. Use **R** / **B** in the supervisor, `.\scripts\restart-dev.ps1`, or Option B/C terminals.

**Optional program-like window (no Electron):** open http://127.0.0.1:5173 in Edge/Chrome → Install app / Open as app, then use the in-app **Fullscreen** control.

### Option B — Two manual terminals (classic)

**Terminal 1 — API (port 8000)**

```powershell
# Prefer no --reload for large saves; add --reload only when iterating on Python.
.\.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — UI (port 5173)**

```powershell
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open http://127.0.0.1:5173

Use the in-app **Fullscreen** control for a chrome-free play surface. Optional (SIM-345 path B): Edge/Chrome → **Install app** / **Open as app** for a standalone window without shipping Electron/Tauri.

### Option C — Three terminals (recommended when actively developing)

Use this when you want clean log streams and a dedicated shell for seed/tests:

| Terminal | Purpose | Command |
|----------|---------|---------|
| 1 | Backend API | `uvicorn backend.main:app --reload` |
| 2 | Frontend Vite | `cd frontend && npm run dev` |
| 3 | Seed / pytest / one-off scripts | `python -m backend.seed`, `pytest`, etc. |

The Vite dev server proxies **`/api`** and **`/static`** to the backend (`frontend/vite.config.js`). **Logos load from the backend** at `http://127.0.0.1:8000/static/logos/...` (or via the `/static` proxy) — not from the React bundle.


### Frontend env overrides

Create `frontend/.env.local` if needed:

```text
VITE_API_BASE_URL=http://127.0.0.1:8000
VITE_STATIC_ORIGIN=http://127.0.0.1:8000
```

---

## URLs

| URL | Service |
|-----|---------|
| http://127.0.0.1:5173 | React UI (dev) |
| http://127.0.0.1:8000 | FastAPI API |
| http://127.0.0.1:8000/docs | Swagger / OpenAPI |
| http://127.0.0.1:8000/static/logos/... | Logo assets |

---

## OneDrive / cloud-sync pitfalls

**Strong recommendation:** Keep the project **outside** OneDrive, Dropbox, or iCloud sync folders.

SQLite (`full_count.sqlite3`, or legacy `ootp_sim.sqlite3`) uses WAL mode (`-shm`, `-wal` sidecar files). Cloud sync causes:

- `database is locked` errors during seed or sim
- Partial/corrupt DB copies
- `seed_database()` failing to drop schema (Windows file handles)

**If you must use a synced folder:**

1. Pause sync before seeding or bulk sim
2. Stop backend completely before `python -m backend.seed`
3. Delete `full_count.sqlite3` / `ootp_sim.sqlite3` and matching `-shm`/`-wal` sidecars together
4. Consider keeping the repo on a local-only path (e.g. `C:\dev\full-count` after SIM-491 Stage D)

---

## Database seed and reset

### How seeding works

| Function | When it runs | Behavior |
|----------|--------------|----------|
| `ensure_seeded()` | FastAPI startup (`lifespan`) | Seeds only if `CurrentSeasonState` id=1 missing |
| `seed_database()` | CLI `python -m backend.seed` | If already seeded, runs `repair_database()` and leaves world content in place |
| `reset_database(force=True)` | Explicit full reseed / template reset | Drops and recreates the world |
| `POST /api/sim/reset-world` | UI / API call | Re-seeds the **active `.sim`** from its source template (`world_io.reset_active_world`), preserving name/path and marking it dirty. Dirty worlds need save or `confirm_discard=true`. |

> **Do not confuse the two reset styles:** the raw CLI seed command is intentionally non-destructive when a world exists; the managed-world `reset-world` endpoint is intentionally destructive and re-seeds the active save from its source template.

### Full reset (back to year 2000, erase history)

1. **Stop** backend (and any job using the DB)
2. Delete SQLite files at repo root:

```powershell
Remove-Item -Force full_count.sqlite3, full_count.sqlite3-shm, full_count.sqlite3-wal,
  ootp_sim.sqlite3, ootp_sim.sqlite3-shm, ootp_sim.sqlite3-wal -ErrorAction SilentlyContinue
```

3. Re-seed (default profile is `commissioner`; use the full profile for the eight-league world):

```powershell
.\.venv\Scripts\python -m backend.seed
# Full eight-league world instead:
$env:OOTP_SEED_PROFILE="full"; .\.venv\Scripts\python -m backend.seed
```

4. Restart backend — `ensure_seeded()` will populate fresh data

### Re-seed after `seed_data.py` or logo changes

Same as full reset **or** ensure no `CurrentSeasonState` exists. You cannot hot-reload league structure into an existing DB via seed alone — seed is all-or-nothing on empty state.

**Workflow:**

```powershell
# 1. Stop backend
# 2. Delete DB files (above)
# 3.
.\.venv\Scripts\python -m backend.seed
# 4. Restart backend
```

### Schema upgrades without full re-seed

`backend/database.py` → `_ensure_schema_upgrades()` adds columns/tables on startup without wiping data. This is **not** a content reset — only schema migration.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

### Database isolation (SIM-521)

`tests/conftest.py` points every pytest process at a throwaway SQLite file under a temp dir (`FULL_COUNT_DATABASE_URL` / legacy `OOTP_DATABASE_URL`, plus isolated saves/templates dirs). It also sets `FULL_COUNT_SIM_SYNC=1` (aliased to `OOTP_SIM_SYNC`) so bulk sim API routes run in-process (no background job workers holding the test DB).

| Mode | Behavior |
| --- | --- |
| Default (one process) | One shared test DB for the session; pytest runs tests serially inside the process. |
| `pytest -n` / xdist | Supported only because **each worker process** creates its own temp DB. Do not force a shared `OOTP_DATABASE_URL` across workers. |
| Multi-process against one file | **Not supported** — same-file writers deadlock / time out (Windows exit `4294967295` on long broad runs). |

**Clean slate:** prefer `reset_database()` or `seed_database(force=True)` when a test asserts calendar/phase. Bare `seed_database()` is a repair no-op when the world is already seeded and can inherit leftover rows.

Mark heavy drop+reseed suites with `@pytest.mark.serial` when documenting that they must stay process-serial. Cyclic-FK `SAWarning` on `drop_all` is filtered in `pyproject.toml` (expected schema cycle; not a test failure).

Focused suites used by recent FA work still pass under serial invocation, e.g.:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_free_agent_preferences.py tests/test_free_agent_offers.py tests/test_free_agency.py tests/test_relegation_rules.py tests/test_system.py::test_sim_advance_days_endpoint -q
```

---

## Production build

```powershell
cd frontend
npm run build
cd ..
.\.venv\Scripts\python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

If `frontend/dist/index.html` exists, `backend/main.py` mounts it at `/`.

---

## Troubleshooting

### Logos show colored initials instead of PNGs

1. Backend must be running on port 8000
2. PNG in correct flat folder (`static/logos/teams/`, not nested)
3. Filename must fuzzy-match team city + nickname (see [logos.md](logos.md))
4. Hard-refresh after adding files (folder changes are picked up without restart; re-seed only if you need DB colors rewritten)

### `Missing venv at .venv\Scripts\python.exe`

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

### Port already in use

`start-dev.ps1` attempts to free 8000/5173. Manually:

```powershell
netstat -ano | findstr ":8000"
# Stop-Process -Id <pid> -Force
```

### API 404 / CORS in dev

Confirm Vite is on 5173 and backend on 8000. Check `frontend/vite.config` proxy settings if customized.

### `python -m backend.seed` prints nothing / world unchanged

Database was already seeded. Delete DB files and retry (see Full reset above).

### Sim feels slow / UI stutters on "Sim to next event"

Use bulk advance endpoints (`advance-days`, `to-season-milestone`, `full-season`) — see [simulation.md](simulation.md). Single-step sim writes full game logs and pauses for review.

---

## AuthoringKit (shared UI primitives)

`frontend/src/components/AuthoringKit.jsx` provides reusable authoring components:

| Export | Purpose |
|--------|---------|
| `Field`, `TextInput`, `SelectInput`, `TextAreaInput` | Form controls |
| `ToggleField` | Boolean toggles |
| `ActionButton` | Primary/danger actions |
| `HelpPanel`, `HelpCallout`, `HelpList`, `HelpFieldGuide`, `HelpText`, `ExampleBlock` | Inline documentation |
| `SectionNavigator` | Jump links between form sections |
| `JsonPreview` | Debounced outbound JSON preview |
| `StatusBanner` | Success/error/info banners |
| `AuthoringErrorBoundary` | Catches render crashes |
| `AuthoringPageGrid` | Two-column form + sidebar layout |
| `StatPill` | Authoring snapshot counts |

Draft persistence: `frontend/src/lib/authoringDraft.js` + `storageKeys.js` — primary keys `full-count-authoring:create-league` / `full-count-authoring:create-tournament` (legacy `ootp-authoring:*` still read).

## BQ ladder docs

The World Rules milestone ladder is **custom rows only** after SIM-488. See [bq-ladder.md](bq-ladder.md); older references to a built-in/premade pack or “use built-ins” opt-in are stale.
