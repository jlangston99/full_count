# Frontend edit loop (Phase 1)

Local workflow to **edit the React UI and see changes hot-reload**. This is **code + Vite HMR**, not an in-game drag-and-drop / WYSIWYG page builder.

Parent epic: SIM-370. Story: SIM-379.

---

## One-command start (Windows)

**Recommended:** open the sim in Windows Terminal (hotkeys R/B/L/Q work there) from any shell:

```powershell
.\scripts\open-dev-wt.ps1
```

Or run the supervisor directly in the current terminal, from the repository root:

```powershell
.\scripts\start-dev.ps1
```

Faster when `frontend/dist` is already built (skips the initial `npm run build`):

```powershell
.\scripts\start-dev.ps1 -SkipFrontendBuild
```

Cold restart from any terminal:

```powershell
.\scripts\restart-dev.ps1
```

| URL | What |
|-----|------|
| http://127.0.0.1:5173 | Live UI (edit here) |
| http://127.0.0.1:8000 | FastAPI |
| http://127.0.0.1:8000/docs | OpenAPI |

Supervisor keys (focus the `start-dev` terminal in Windows Terminal / external PowerShell): **R** both, **B** backend, **L** logs, **Q** quit. If keys do nothing in Cursor/VS Code, use `.\scripts\restart-dev.ps1`.

**Stability defaults:** uvicorn without `--reload`, job-exit auto-restart ON, schema-lock clear on restart, health watch that waits through boot before counting failures. Opt out / opt in: `-NoHealthRestart`, `-NoAutoRestart`, `-Reload`. Details: [dev-setup.md](dev-setup.md).

---

## Edit → see it live

1. Leave `start-dev.ps1` running (API :8000 + Vite :5173).
2. Open **http://127.0.0.1:5173** in a browser (or Cursor Simple Browser).
3. Change a file under `frontend/src/` and save.
4. The browser updates via Vite HMR — no manual rebuild for normal UI edits.

### Where layout lives

| Area | Path |
|------|------|
| Shell, routes, header chrome | `frontend/src/App.jsx` |
| Sidebar / nav | `frontend/src/components/Sidebar.jsx` |
| Pages / screens | `frontend/src/pages/` |
| Shared UI | `frontend/src/components/` |
| Theme tokens / CSS variables | `frontend/src/index.css`, `frontend/src/lib/skins.js` |

---

## API proxy and logos

`frontend/vite.config.js` proxies:

- `/api` → `http://127.0.0.1:8000`
- `/static` → `http://127.0.0.1:8000`

Logos are served by the **backend** (`/static/logos/...`), not bundled into React. Keep the API up while editing the UI or marks fall back to colored initials.

Optional overrides in `frontend/.env.local`:

```text
VITE_API_BASE_URL=http://127.0.0.1:8000
VITE_STATIC_ORIGIN=http://127.0.0.1:8000
```

---

## What this is / is not

| Is | Is not |
|----|--------|
| Edit source in Cursor / any editor | In-game drag-drop layout editor |
| Instant HMR preview at :5173 | Storybook component sandbox (optional later) |
| Same stack as production React UI | A separate “design mode” product |

For install, seed, and troubleshooting, see [dev-setup.md](dev-setup.md).

For the **deferred** in-product WYSIWYG page builder epic (concept / A/C only — not implemented), see [wysiwyg-page-builder.md](wysiwyg-page-builder.md) (SIM-422).
