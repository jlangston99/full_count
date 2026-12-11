"""Skill rating draws scaled to a nation's max_pot (SIM-286 D)."""

from __future__ import annotations

import random

# Full-cap reference span for scaling skill means (80 - 20).
_SKILL_FULL_SPAN = 60.0


def clamp_skill(value: int | float, low: int, high: int) -> int:
    """Clamp a number to an integer skill range."""
    return max(low, min(high, int(round(value))))


def scaled_skill_draw(
    rng: random.Random,
    mean: float,
    sigma: float,
    *,
    max_pot: int,
    hard_cap: int | None = None,
) -> int:
    """
    Draw a skill rating whose mean tracks nation quality instead of pinning at the cap.

    At max_pot=80 the legacy means/sigmas are unchanged. Lower caps scale the
    height-above-20 and sigma so typical players sit below the ceiling.
    """
    high = max(20, min(80 if hard_cap is None else hard_cap, max_pot))
    span = max(1.0, float(high - 20))
    ratio = span / _SKILL_FULL_SPAN
    adj_mean = 20.0 + (float(mean) - 20.0) * ratio
    adj_sigma = max(2.5, float(sigma) * max(0.4, ratio))
    return clamp_skill(rng.normalvariate(adj_mean, adj_sigma), 20, high)
