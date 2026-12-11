"""
In-world clock: Day X in Year 2XXX, epoch 2000.

Storage still uses ``datetime.date`` (Jan 1 of the season year is Day 1).
Nothing in the UI should show months, weekdays, or wall-clock timestamps.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

EPOCH_YEAR = 2000
EPOCH_DATE = date(EPOCH_YEAR, 1, 1)


def is_in_world_season(season: int | None) -> bool:
    """True when ``season`` is on or after the first year of baseball (2000)."""
    if season is None:
        return False
    try:
        return int(season) >= EPOCH_YEAR
    except (TypeError, ValueError):
        return False


def prior_completed_season(current_season: int) -> int | None:
    """Season that just finished before ``current_season``, or None at world epoch.

    Opening offseason of year 2000 has no prior baseball season — never invent 1999.
    """
    prior = int(current_season) - 1
    return prior if prior >= EPOCH_YEAR else None


def day_of_year(on_date: date | None, season: int | None = None) -> int | None:
    """1-based day of the in-world season year.

    When ``season`` is supplied it is authoritative: a date may roll into the
    next calendar year during a long season, but the in-world year must not.
    Without a season, fall back to the date's own calendar year.
    """
    if on_date is None:
        return None
    anchor_year = int(season) if season is not None else int(on_date.year)
    return (on_date - date(anchor_year, 1, 1)).days + 1


def clock_from_date(on_date: date | None, season: int | None = None) -> tuple[int | None, int | None]:
    """Return ``(day, year)`` for display.

    ``season`` is the single source of truth for the displayed year whenever
    provided. The day is measured from that season's Jan 1 anchor, so dates
    after Dec 31 continue as Day 367+ instead of wrapping to Day 1 of the next
    calendar year. With no explicit season, preserve legacy date-year behavior.
    """
    if on_date is not None:
        if season is not None:
            anchor_year = int(season)
            return (on_date - date(anchor_year, 1, 1)).days + 1, anchor_year
        year = int(on_date.year)
        return (on_date - date(year, 1, 1)).days + 1, year
    if season is not None:
        return None, int(season)
    return None, None


def format_sim_clock(day: int | None, year: int | None) -> str | None:
    """``Day 47, 2006`` — year alone if there is no day."""
    if day is not None and year is not None:
        return f"Day {int(day)}, {int(year)}"
    if year is not None:
        return str(int(year))
    if day is not None:
        return f"Day {int(day)}"
    return None


def date_from_year_day(year: int, day: int) -> date:
    """Invert Day X / Year Y to the stored ``date`` (Day 1 = Jan 1)."""
    return date(int(year), 1, 1) + timedelta(days=max(1, int(day)) - 1)


def clock_fields(on_date: date | None, season: int | None = None, *, fallback_day: int | None = None) -> dict[str, Any]:
    """Payload fragment: day, year, display_day."""
    day, year = clock_from_date(on_date, season)
    if day is None and fallback_day is not None:
        day = int(fallback_day)
    return {
        "day": day,
        "year": year,
        "display_day": format_sim_clock(day, year),
    }
