"""
FILE GUIDE — human-readable advancement rule text
=================================================
What this file does:
    Turns a tournament advancement rule (database row) into a plain-English
    sentence for the UI, e.g. "Top 2 teams from each group advance to Stage 2."

Who calls it:
    `serializers.py` when building tournament stage payloads for the frontend.

Key concepts:
    - qualifier_type: top_n, rank_n, winner, etc. changes the wording.
    - from_group: when set, the sentence refers to one pool; otherwise "each group".
"""

from __future__ import annotations

from backend.models import TournamentAdvancementRule


def describe_advancement_rule(
    rule: TournamentAdvancementRule,
    *,
    from_group: str | None,
    to_stage_number: int | None,
) -> str:
    """Build a one-sentence description of who advances under this rule."""
    destination = f"Stage {to_stage_number}" if to_stage_number is not None else "the next stage"
    group_label = from_group or "each group"
    qualifier_type = rule.qualifier_type or "top_n"
    spots = rule.spots or 0

    if qualifier_type == "top_n":
        if from_group:
            return f"Top {spots} teams from {group_label} advance to {destination}."
        return f"Top {spots} teams from each group advance to {destination}."
    if qualifier_type == "rank_n":
        suffix = "st" if spots == 1 else "nd" if spots == 2 else "rd" if spots == 3 else "th"
        if from_group:
            return f"The {spots}{suffix}-place finisher from {group_label} advances to {destination}."
        return f"The {spots}{suffix}-place finisher from each group advances to {destination}."
    if qualifier_type in {"winner", "series_winner"}:
        label = "Champion" if spots == 1 else f"Top {spots} finishers"
        return f"{label} from this stage advance to {destination}."
    if qualifier_type == "race_qualified":
        return f"All teams that reach the win threshold advance to {destination}."
    return f"{spots} teams advance from {group_label} to {destination}."
