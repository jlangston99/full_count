"""
================================================================================
FILE GUIDE — logo_review/defaults.py (what the reviewer suggests, per queue)
================================================================================

What this file does:
    Works out a sensible starting position for each duplicate set so you are
    confirming a proposal rather than deciding from scratch 5,000 times.

The rule that matters:
    A copy in a DIFFERENT folder is a tag, not waste. The Dodgers mark filed
    under both !L and !A is doing real work in both places. So nothing is ever
    suggested for deletion just because another folder holds the same bytes —
    only extra copies WITHIN a single folder are proposed for removal.

Suggestions are only defaults. Every one is overridable in the UI.
================================================================================
"""

from __future__ import annotations

from . import naming

# Fewer issues is better; ties break toward the more descriptive filename.
_ISSUE_WEIGHT = {
    "copy marker": 100,   # " - Copy" is never the one to keep
    "svg in stem": 40,
    "spaces": 20,
    "source suffix": 10,
    "era": 8,
    "one hex group": 5,
    "needs city and nickname": 30,
}


def name_score(stem: str) -> int:
    """Lower is better. Ranks which filename is the most spec-compliant."""
    report = naming.analyse(stem)
    score = sum(_ISSUE_WEIGHT.get(issue, 15) for issue in report["issues"])
    if report["category"] == "main":
        score -= 30      # already has colours: the ideal keeper
    elif report["category"] == "variant":
        score -= 20
    elif report["category"] == "missing colors":
        score -= 10
    score -= min(len(report["name_tokens"]), 4) * 2   # prefer descriptive names
    score += len(stem) // 40                          # mild nudge against rambling names
    return score


def pick_keeper(members: list[dict]) -> int:
    """Choose which file in a group survives."""
    def rank(member: dict) -> tuple:
        return (
            name_score(member["stem"]),
            -(member.get("width") or 0) * (member.get("height") or 0),  # bigger art wins
            -(member.get("has_alpha") or 0),                            # transparency wins
            member["id"],                                               # stable tiebreak
        )

    return min(members, key=rank)["id"]


def suggest_for_set(queue: str, members: list[dict]) -> dict[int, str]:
    """Return {file_id: 'keep' | 'delete'} as the opening position for a set."""
    if queue == "A":
        # Every copy sits in one folder, so the extras carry no filing value.
        keeper = pick_keeper(members)
        return {m["id"]: ("keep" if m["id"] == keeper else "delete") for m in members}

    if queue == "B":
        # Keep one copy per tag folder. Only within-folder pileups are waste.
        by_folder: dict[str, list[dict]] = {}
        for member in members:
            by_folder.setdefault(member["folder_tag"], []).append(member)
        decisions: dict[int, str] = {}
        for group in by_folder.values():
            keeper = pick_keeper(group)
            for member in group:
                decisions[member["id"]] = "keep" if member["id"] == keeper else "delete"
        return decisions

    # Queue C: the images genuinely differ, so nothing is proposed for deletion.
    # Your eyes decide this one.
    return {member["id"]: "keep" for member in members}
