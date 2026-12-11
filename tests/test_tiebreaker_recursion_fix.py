"""Regression: tied bands with equal tiebreaker wins must not recurse infinitely."""

from __future__ import annotations

from collections import Counter
from datetime import date
from unittest.mock import MagicMock

from backend.sim.group_tiebreakers import GroupTiebreakerContext, _resolve_tied_band


def test_equal_tiebreaker_win_band_does_not_recurse() -> None:
    """Three teams each with one TB win should fall through to round-robin, not loop."""
    stage = MagicMock()
    stage.id = 1
    stage.tournament_id = 99
    stage.tournament = MagicMock(season=2000)

    entries = []
    for team_id in (10, 20, 30):
        entry = MagicMock()
        entry.team_id = team_id
        entry.seed = team_id
        entries.append(entry)

    records = {}
    for entry in entries:
        record = MagicMock()
        record.wins = 1
        record.runs_per_out = 0.5
        record.runs_allowed_per_def_out = 0.5
        records[entry.team_id] = record

    context = GroupTiebreakerContext(
        stage=stage,
        group_id=1,
        records=records,
        games_by_pair={},
    )

    db = MagicMock()
    tb_wins = Counter({10: 1, 20: 1, 30: 1})

    def fake_tb_counts(_db, _context, team_ids):
        return Counter({tid: tb_wins[tid] for tid in team_ids})

    import backend.sim.group_tiebreakers as gt

    original = gt._tiebreaker_win_counts
    original_rr = gt._round_robin_tiebreaker_games
    gt._tiebreaker_win_counts = fake_tb_counts
    gt._round_robin_tiebreaker_games = lambda *_args, **_kwargs: entries[:]
    try:
        ordered = _resolve_tied_band(
            db,
            context,
            entries,
            rng=__import__("random").Random(0),
            allow_simulation=True,
        )
    finally:
        gt._tiebreaker_win_counts = original
        gt._round_robin_tiebreaker_games = original_rr

    assert len(ordered) == 3
    assert {entry.team_id for entry in ordered} == {10, 20, 30}
