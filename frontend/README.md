# Frontend (React + Vite)

Commissioner UI for **FULL COUNT**. Edit here; Vite hot-reloads at **http://127.0.0.1:5173**.

> **Phase 1 edit loop** = code + HMR. There is no in-app WYSIWYG / drag-drop layout builder.

## Start with the rest of the stack

From the **repo root** (recommended):

```powershell
.\scripts\start-dev.ps1
# or, if dist/ already exists:
.\scripts\start-dev.ps1 -SkipFrontendBuild
```

Frontend-only (API must already be on :8000 for data + logos):

```powershell
npm run dev -- --host 127.0.0.1 --port 5173
```

## Edit loop

1. Open http://127.0.0.1:5173
2. Change files under `src/` → save → browser updates (HMR)
3. Prefer editing pages/components/CSS; leave `start-dev` running so `/api` and `/static` stay proxied to the backend

| Path | Role |
|------|------|
| `src/App.jsx` | Shell, routes |
| `src/pages/` | Screens |
| `src/components/` | Shared UI |
| `src/index.css`, `src/lib/skins.js` | Theme / tokens |
| `vite.config.js` | Dev server; `/api` + `/static` → :8000 |

Full runbook: [`docs/frontend-edit-loop.md`](../docs/frontend-edit-loop.md).
