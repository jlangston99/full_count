# =============================================================================
# FILE GUIDE — backend/sim/log_writer.py
# =============================================================================
# What this file does:
#   Turns raw game events into short, readable sentences for the play-by-play
#   log shown to players (walks, strikeouts, home runs, steals, pitching changes).
#
# In plain English:
#   The game engine decides *what* happened; this file decides *how to say it*
#   in natural language, like a radio announcer caption.
#
# It does NOT simulate games — it only formats text strings.
# =============================================================================

from __future__ import annotations


# -----------------------------------------------------------------------------
# Plate appearance descriptions
# -----------------------------------------------------------------------------


def describe_plate_appearance(
    event_type: str,
    batter_name: str,
    pitcher_name: str,
    runs_scored: int = 0,
    outs_recorded: int = 0,
    fielder_name: str | None = None,
) -> str:
    """Return a one-line play-by-play sentence for a batter's plate appearance."""
    if event_type == "walk":
        return f"{batter_name} draws a walk against {pitcher_name}."
    if event_type == "hbp":
        return f"{batter_name} is hit by a pitch from {pitcher_name}."
    if event_type == "strikeout":
        return f"{pitcher_name} strikes out {batter_name}."
    if event_type == "single":
        return _with_runs(f"{batter_name} singles.", runs_scored)
    if event_type == "double":
        return _with_runs(f"{batter_name} drives a double into the gap.", runs_scored)
    if event_type == "triple":
        return _with_runs(f"{batter_name} triples to deep center.", runs_scored)
    if event_type == "hr":
        if runs_scored == 4:
            return f"{batter_name} launches a grand slam off {pitcher_name}."
        return _with_runs(f"{batter_name} belts a home run.", runs_scored)
    if event_type == "sf":
        return _with_runs(f"{batter_name} hits a sacrifice fly.", runs_scored)
    if event_type == "gdp":
        return f"{batter_name} grounds into a double play."
    if event_type == "error":
        if fielder_name:
            return _with_runs(f"{batter_name} reaches on an error by {fielder_name}.", runs_scored)
        return _with_runs(f"{batter_name} reaches on an error.", runs_scored)
    if event_type == "out":
        if outs_recorded == 2:
            return f"{batter_name} puts the ball in play, but {pitcher_name}'s defense turns a double play."
        return f"{batter_name} is retired on a ball in play."
    return f"{batter_name} completes a plate appearance."


# -----------------------------------------------------------------------------
# Other in-game events
# -----------------------------------------------------------------------------


def describe_steal(runner_name: str, success: bool) -> str:
    """Return a sentence describing a stolen-base attempt."""
    if success:
        return f"{runner_name} steals second."
    return f"{runner_name} is caught stealing second."


def describe_pitching_change(team_name: str, outgoing_name: str, incoming_name: str) -> str:
    """Return a sentence describing a relief pitching change."""
    return f"{team_name} makes a pitching change: {incoming_name} replaces {outgoing_name}."


def describe_ghost_runner(runner_name: str, base: int = 2) -> str:
    """Return a sentence for automatic extra-inning runner placement (SIM-247 / SIM-293)."""
    label = {1: "first", 2: "second", 3: "third"}.get(int(base), "second")
    return f"Automatic runner {runner_name} is placed on {label} base."


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def ending_count_for_result(event_type: str, *, salt: int = 0) -> tuple[int, int]:
    """
    Plausible balls-strikes at PA resolution (engine is not pitch-by-pitch).

    Deterministic from ``salt`` so bulk sims stay seed-stable without consuming RNG.
    """
    pick = abs(int(salt)) % 3
    if event_type == "walk":
        return ((3, 0), (3, 1), (3, 2))[pick]
    if event_type == "strikeout":
        return ((0, 2), (1, 2), (2, 2))[pick]
    if event_type == "hbp":
        return ((0, 0), (1, 0), (2, 1))[pick]
    bip = ((0, 0), (1, 1), (2, 1), (0, 1), (1, 0), (2, 2))
    return bip[abs(int(salt)) % len(bip)]


def _with_runs(base: str, runs_scored: int) -> str:
    """Append run-scoring text when a hit drives in one or more runs."""
    if runs_scored <= 0:
        return base
    if runs_scored == 1:
        return f"{base} One run scores."
    return f"{base} {runs_scored} runs score."
