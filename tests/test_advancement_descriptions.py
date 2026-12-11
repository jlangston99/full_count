"""FILE GUIDE
This file checks that tournament advancement rules are described in plain
English for players. For example, it verifies that "top 8 from each group"
and "2nd place from Group A" produce the right readable sentences.
"""

from backend.tournament_advancement_descriptions import describe_advancement_rule


# ---------------------------------------------------------------------------
# Test doubles — fake rule objects for description checks
# ---------------------------------------------------------------------------

class _Rule:
    def __init__(self, qualifier_type: str, spots: int):
        self.qualifier_type = qualifier_type
        self.spots = spots


# ---------------------------------------------------------------------------
# Advancement rule wording
# ---------------------------------------------------------------------------

def test_describe_top_n_from_each_group() -> None:
    """When the rule says the top N from every group advance, the text names that count and stage."""
    # Plain: pretend the rule is "top 8 from each group go to stage 2"
    rule = _Rule("top_n", 8)
    text = describe_advancement_rule(rule, from_group=None, to_stage_number=2)
    # Plain: the sentence should say exactly how many teams move on
    assert text == "Top 8 teams from each group advance to Stage 2."


def test_describe_rank_n_from_group() -> None:
    """When only one finishing place from a named group advances, the text names the group and rank."""
    # Plain: pretend the rule is "2nd place from Group A goes to stage 3"
    rule = _Rule("rank_n", 2)
    text = describe_advancement_rule(rule, from_group="Group A", to_stage_number=3)
    # Plain: the sentence should name the group, the place, and the destination stage
    assert text == "The 2nd-place finisher from Group A advances to Stage 3."
