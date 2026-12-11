#!/usr/bin/env python3
"""
SIM-459 — On-demand full save repair (CLI).

Runs ``repair_database`` on the currently active world (saves/.active.json).
Does not hang API boot — use this (or Settings → Repair save) when a legacy
save needs the full data repair pass.

Schema migration remains automatic on load via init_db.
Full data repair is intentional only.

Usage (from repo root, with venv active if you use one):

    python scripts/repair_save.py

Optional: activate a specific .sim first via the app or world API, then run.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from backend.world_io import bootstrap_world_system, has_active_world, world_status
    from backend.save_repair import run_repair_sync_with_printer

    # Bind the last active save without full repair (same as API boot).
    bootstrap_world_system()
    if not has_active_world():
        print("No active world. Load a save in the app first, then re-run.", file=sys.stderr)
        return 1

    status = world_status()
    active = status.get("active") or {}
    print(f"Repairing: {active.get('path') or active.get('name') or '(active save)'}")

    def _print(info: dict) -> None:
        step = info.get("step") or "…"
        pct = info.get("pct")
        if pct is not None:
            print(f"  [{pct:3d}%] {step}")
        else:
            print(f"  {step}")

    job = run_repair_sync_with_printer(_print)
    print(job.get("message") or job.get("status"))
    if job.get("status") == "failed":
        return 1
    if job.get("status") == "cancelled":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
