"""Mini-table tiebreakers replay until a 2-1-0 round, not stats."""

from __future__ import annotations

import random
from unittest.mock import MagicMock

from backend.sim import group_tiebreakers as gt
from backend.sim.group_tiebreakers import GroupTiebreakerContext, _round_robin_tiebreaker_games
from collections import Counter

from backend.sim.tiebreakers import TiebreakerContext, _three_team_round_robin, _two_team_mini_table


def _club(team_id: int, name: str) -> MagicMock:
    team = MagicMock()
    team.id = team_id
    team.name = name
    team.nick_name = name
    team.wins = 90
    team.losses = 72
    team.league_id = 1
    return team


def test_circular_season_h2h_plays_mini_table_games(monkeypatch) -> None:
    """A 1-1-1 mini table from season H2H used to fall to stats; now it plays."""
    from backend.sim import tiebreakers

    teams = [_club(1, "A"), _club(2, "B"), _club(3, "C")]

    def fake_h2h(_db, team_a_id, team_b_id, _context):
        # A beat B, B beat C, C beat A — circular.
        table = {
            (1, 2): (1, 0),
            (2, 1): (0, 1),
            (2, 3): (1, 0),
            (3, 2): (0, 1),
            (3, 1): (1, 0),
            (1, 3): (0, 1),
        }
        return table[(team_a_id, team_b_id)]

    played: list[frozenset[int]] = []

    def fake_sim(_db, home, away, _context):
        played.append(frozenset({home.id, away.id}))
        winner_id = {frozenset({1, 2}): 1, frozenset({1, 3}): 1, frozenset({2, 3}): 2}[frozenset({home.id, away.id})]
        return home if home.id == winner_id else away

    monkeypatch.setattr(tiebreakers, "_head_to_head_record", fake_h2h)
    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", fake_sim)
    monkeypatch.setattr(tiebreakers, "_rank_by_standings_chain", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("stats")))

    winners = _three_team_round_robin(
        MagicMock(),
        teams,
        spots=1,
        context=TiebreakerContext(season=2006, rng=random.Random(0)),
    )
    assert winners[0].id == 1
    assert len(played) == 3


def test_played_mini_table_replays_after_circular_round(monkeypatch) -> None:
    """If the first played round is 1-1-1, play another until someone goes 2-0."""
    from backend.sim import tiebreakers

    teams = [_club(1, "A"), _club(2, "B"), _club(3, "C")]
    monkeypatch.setattr(tiebreakers, "_head_to_head_record", lambda *_a, **_k: (0, 0))
    monkeypatch.setattr(tiebreakers, "_rank_by_standings_chain", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("stats")))

    # Pool order A,B,C → pairs AB, AC, BC. First round circular, second A goes 2-0.
    queue = [2, 1, 3, 1, 1, 2]

    def fake_sim(_db, home, away, _context):
        winner_id = queue.pop(0)
        return home if home.id == winner_id else away

    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", fake_sim)

    winners = _three_team_round_robin(
        MagicMock(),
        teams,
        spots=1,
        context=TiebreakerContext(season=2006, rng=random.Random(0)),
    )
    assert winners[0].id == 1
    assert queue == []


def test_group_mini_table_replays_circular_round(monkeypatch) -> None:
    """Group TB mini-table plays a second round of new games after a 1-1-1 cycle."""
    entries = []
    for team_id in (10, 20, 30):
        entry = MagicMock()
        entry.team_id = team_id
        entry.seed = team_id
        entries.append(entry)
    by_id = {entry.team_id: entry for entry in entries}

    # Pairs 10-20, 10-30, 20-30. Circular then 10 goes 2-0.
    queue = [20, 10, 30, 10, 10, 20]

    def fake_game(_db, _context, entry_a, entry_b, rng):
        winner_id = queue.pop(0)
        return by_id[winner_id]

    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_if_needed", fake_game)
    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_game", fake_game)
    monkeypatch.setattr(
        gt,
        "_resolve_two_team_tie",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("two-team")),
    )
    monkeypatch.setattr(
        gt,
        "_break_band_by_runs_outs",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("stats")),
    )

    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair={},
    )
    ordered = _round_robin_tiebreaker_games(MagicMock(), context, entries, rng=random.Random(0))
    assert [entry.team_id for entry in ordered] == [10, 20, 30]
    assert queue == []


def test_two_team_split_plays_instead_of_run_diff(monkeypatch) -> None:
    """A 1-1 two-club mini table plays a game even when run differential is lopsided."""
    from backend.sim import tiebreakers

    team_a, team_b = _club(1, "A"), _club(2, "B")
    monkeypatch.setattr(tiebreakers, "_head_to_head_record", lambda *_a, **_k: (1, 1))
    played: list[int] = []

    def fake_sim(_db, home, away, _context):
        played.append(home.id)
        return team_a

    monkeypatch.setattr(tiebreakers, "_simulate_tiebreaker_game", fake_sim)

    winner = _two_team_mini_table(
        MagicMock(),
        team_a,
        team_b,
        TiebreakerContext(season=2006, rng=random.Random(0)),
    )
    assert winner.id == 1
    assert len(played) == 1


def test_two_team_h2h_leader_skips_extra_game(monkeypatch) -> None:
    from backend.sim import tiebreakers

    team_a, team_b = _club(1, "A"), _club(2, "B")
    monkeypatch.setattr(tiebreakers, "_head_to_head_record", lambda *_a, **_k: (2, 1))
    monkeypatch.setattr(
        tiebreakers,
        "_simulate_tiebreaker_game",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("should not play")),
    )

    winner = _two_team_mini_table(
        MagicMock(),
        team_a,
        team_b,
        TiebreakerContext(season=2006, rng=random.Random(0)),
    )
    assert winner.id == 1


def test_two_team_group_split_plays_until_tb_leads(monkeypatch) -> None:
    """Split group H2H plays a new TB game; a 1-1 TB pair plays another."""
    entry_a = MagicMock(team_id=10, seed=1)
    entry_b = MagicMock(team_id=20, seed=2)
    game_a = MagicMock(home_team_id=10, away_team_id=20, home_score=4, away_score=1)
    game_b = MagicMock(home_team_id=20, away_team_id=10, home_score=5, away_score=0)
    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair={frozenset({10, 20}): [game_a, game_b]},
    )
    tb_games = {"n": 0}

    def fake_tb(_db, _context, _ids):
        if tb_games["n"] == 0:
            return Counter({10: 0, 20: 0})
        if tb_games["n"] == 1:
            return Counter({10: 1, 20: 1})
        return Counter({10: 2, 20: 1})

    def fake_sim(_db, _context, _a, _b, rng):
        tb_games["n"] += 1
        return entry_a

    monkeypatch.setattr(gt, "_tiebreaker_win_counts", fake_tb)
    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_game", fake_sim)
    monkeypatch.setattr(
        gt,
        "_break_band_by_runs_outs",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("stats")),
    )

    ordered = gt._resolve_two_team_tie(
        MagicMock(),
        context,
        entry_a,
        entry_b,
        rng=random.Random(0),
        allow_simulation=True,
    )
    assert [entry.team_id for entry in ordered] == [10, 20]
    assert tb_games["n"] == 2


def test_gac_series_sweep_skips_game_three(monkeypatch) -> None:
    """2-0 pool series ranks by H2H; worse seed still wins without a TB game."""
    entry_a = MagicMock(team_id=10, seed=2)
    entry_b = MagicMock(team_id=20, seed=1)
    sweep = [
        MagicMock(home_team_id=10, away_team_id=20, home_score=3, away_score=1),
        MagicMock(home_team_id=20, away_team_id=10, home_score=0, away_score=3),
    ]
    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair={frozenset({10, 20}): sweep},
    )
    monkeypatch.setattr(
        gt,
        "_simulate_group_tiebreaker_game",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("sweep should not play game 3")),
    )
    ordered = gt._order_by_criteria(
        MagicMock(),
        context,
        [entry_a, entry_b],
        ["h2h", "mini_table"],
        rng=random.Random(0),
        allow_simulation=True,
    )
    assert [entry.team_id for entry in ordered] == [10, 20]


def test_gac_series_split_plays_game_three(monkeypatch) -> None:
    """1-1 pool series on a GAC ladder plays a winner-take-all game."""
    entry_a = MagicMock(team_id=10, seed=2)
    entry_b = MagicMock(team_id=20, seed=1)
    split = [
        MagicMock(home_team_id=10, away_team_id=20, home_score=3, away_score=1),
        MagicMock(home_team_id=20, away_team_id=10, home_score=4, away_score=0),
    ]
    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair={frozenset({10, 20}): split},
    )
    tb_calls = {"n": 0}

    def fake_tb(_db, _context, _ids):
        if tb_calls["n"] == 0:
            return Counter({10: 0, 20: 0})
        return Counter({10: 1, 20: 0})

    def fake_sim(_db, _context, _a, _b, rng):
        tb_calls["n"] += 1
        return entry_a

    monkeypatch.setattr(gt, "_tiebreaker_win_counts", fake_tb)
    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_game", fake_sim)
    ordered = gt._order_by_criteria(
        MagicMock(),
        context,
        [entry_a, entry_b],
        ["h2h", "mini_table"],
        rng=random.Random(0),
        allow_simulation=True,
    )
    assert [entry.team_id for entry in ordered] == [10, 20]
    assert tb_calls["n"] == 1


def _gac_split_context():
    entry_a = MagicMock(team_id=10, seed=2)
    entry_b = MagicMock(team_id=20, seed=1)
    split = [
        MagicMock(home_team_id=10, away_team_id=20, home_score=3, away_score=1),
        MagicMock(home_team_id=20, away_team_id=10, home_score=4, away_score=0),
    ]
    advance = frozenset({"advance:top_n:2:"})
    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair={frozenset({10, 20}): split},
        rank_prizes={1: advance, 2: advance, 3: frozenset(), 4: frozenset()},
    )
    return context, entry_a, entry_b


def test_gac_split_skips_game_when_both_already_advance(monkeypatch) -> None:
    """1-1 leftover for 1st/2nd with top 2 advancing does not play a deciding game."""
    context, entry_a, entry_b = _gac_split_context()
    tb_calls = {"n": 0}

    def fake_sim(_db, _context, _a, _b, rng):
        tb_calls["n"] += 1
        return entry_a

    monkeypatch.setattr(gt, "_tiebreaker_win_counts", lambda *_a, **_k: Counter({10: 0, 20: 0}))
    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_game", fake_sim)
    ordered = gt._order_by_criteria(
        MagicMock(),
        context,
        [entry_a, entry_b],
        ["h2h", "mini_table"],
        rng=random.Random(0),
        allow_simulation=True,
        rank_start=1,
    )
    assert [entry.team_id for entry in ordered] == [20, 10]
    assert tb_calls["n"] == 0


def test_gac_split_plays_game_when_cutoff_is_on_the_line(monkeypatch) -> None:
    """1-1 leftover for 2nd/3rd with top 2 advancing still plays a deciding game."""
    context, entry_a, entry_b = _gac_split_context()
    tb_calls = {"n": 0}

    def fake_tb(_db, _context, _ids):
        if tb_calls["n"] == 0:
            return Counter({10: 0, 20: 0})
        return Counter({10: 1, 20: 0})

    def fake_sim(_db, _context, _a, _b, rng):
        tb_calls["n"] += 1
        return entry_a

    monkeypatch.setattr(gt, "_tiebreaker_win_counts", fake_tb)
    monkeypatch.setattr(gt, "_simulate_group_tiebreaker_game", fake_sim)
    ordered = gt._order_by_criteria(
        MagicMock(),
        context,
        [entry_a, entry_b],
        ["h2h", "mini_table"],
        rng=random.Random(0),
        allow_simulation=True,
        rank_start=2,
    )
    assert [entry.team_id for entry in ordered] == [10, 20]
    assert tb_calls["n"] == 1


def test_gac_three_team_cycle_plays_mini_table_games(monkeypatch) -> None:
    """Circular mini-table among 3 tied teams plays deciding games."""
    entries = [MagicMock(team_id=team_id, seed=team_id) for team_id in (10, 20, 30)]
    games_by_pair = {
        frozenset({10, 20}): [MagicMock(home_team_id=10, away_team_id=20, home_score=2, away_score=1)],
        frozenset({20, 30}): [MagicMock(home_team_id=20, away_team_id=30, home_score=2, away_score=1)],
        frozenset({30, 10}): [MagicMock(home_team_id=30, away_team_id=10, home_score=2, away_score=1)],
    }
    context = GroupTiebreakerContext(
        stage=MagicMock(),
        group_id=1,
        records={},
        games_by_pair=games_by_pair,
    )
    called = {"n": 0}

    def fake_games(*_a, **_k):
        called["n"] += 1
        return [[entries[0]], [entries[1]], [entries[2]]]

    monkeypatch.setattr(gt, "_bands_by_tiebreaker_games", fake_games)
    ordered = gt._order_by_criteria(
        MagicMock(),
        context,
        entries,
        ["h2h", "mini_table"],
        rng=random.Random(0),
        allow_simulation=True,
    )
    assert [entry.team_id for entry in ordered] == [10, 20, 30]
    assert called["n"] == 1
