# =============================================================================
# FILE GUIDE — backend/sim/__init__.py
# =============================================================================
# What this file is:
#   The "front door" label for the simulation package. Python treats folders
#   with an __init__.py as importable packages; this file marks `backend.sim`
#   as the home for all game-simulation code.
#
# What lives in this package (sibling files):
#   - engine.py          — plays out individual baseball games
#   - calendar.py        — advances the season day by day and phase by phase
#   - schedule.py        — builds the regular-season game calendar
#   - tournament_*.py    — brackets, pools, national/club entries
#   - development.py     — offseason player aging and roster changes
#   - retirement.py      — retirement rules, class report, commissioner overrides
#   - tiebreakers.py     — resolves tied standings with rules or mini-games
#
# Who reads this:
#   Other backend code that does `from backend.sim import ...` or imports
#   specific modules like `backend.sim.engine`.
# =============================================================================

"""Simulation service package — baseball game and season simulation."""
