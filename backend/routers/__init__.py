"""
FILE GUIDE — backend/routers package
====================================

This folder holds FastAPI router modules. Each file defines one slice of the
HTTP API (leagues, teams, simulation, etc.). The app wires them together in
`backend/main.py` via `app.include_router(...)`.

There are no routes in this file itself — it only marks the directory as a
Python package so imports like `from backend.routers import leagues` work.

Who calls these routers:
  - The React frontend (`frontend/src/pages/*`, `frontend/src/components/*`)
    via `fetch` / `useJson` / `postJson` against `/api/...` paths.
  - Automated tests under `tests/` (e.g. `test_nations_api.py`).

Example URLs (spread across routers):
  GET  /api/leagues
  GET  /api/teams/42/roster
  POST /api/sim/next-event
"""

# Router package marker.
