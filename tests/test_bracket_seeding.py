"""FILE GUIDE
This file checks bracket seeding for the World Cup and play-in tournaments.
Stage-2 play-in ranks must get unique Stage-3 seeds, stuck brackets should repair,
cross-pool pairings should interweave, and saving sim progress must not reset play-in.
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import reset_database, seed_database
from backend.sim.playoff_bracket import (
    cross_group_play_in_pairings,
    cross_pool_interweave_seed_map,
    locked_bracket_pairings,
    play_in_first_round_pairings,
    play_in_quarterfinal_pairings,
    standard_bracket_pairings,
)
from backend.sim.tournament_engine import (
    initialize_stage,
    repair_stuck_bracket_stages,
    simulate_bracket_round,
    simulate_pool_stage,
)
from backend.sim.commit import commit_simulation


# ---------------------------------------------------------------------------
# World Cup — stage 2 ranks 2–9 → stage 3 unique seeds
# ---------------------------------------------------------------------------

def test_wildcard_advancers_receive_seeds_after_direct_qualifiers() -> None:
    """Stage-2 ranks 2–9 must enter Playoff Brackets with unique seeds 1..24."""
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.name == "World Cup"))
        assert tournament is not None
        stages = {
            stage.stage_number: stage
            for stage in db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        }
        assert set(stages) == {1, 2, 3, 4, 5}
        group_stage = stages[1]
        second_round = stages[2]
        playoff_brackets = stages[3]
        final_bracket = stages[5]

        initialize_stage(db, group_stage.id)
        db.flush()
        for _ in range(50):
            if group_stage.status == "complete":
                break
            simulate_pool_stage(db, group_stage.id, write_logs=False)
            db.refresh(group_stage)

        assert group_stage.status == "complete"
        assert len(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == final_bracket.id)).all()
        ) == 57

        initialize_stage(db, second_round.id)
        db.flush()
        for _ in range(40):
            if second_round.status == "complete":
                break
            simulate_pool_stage(db, second_round.id, write_logs=False)
            db.refresh(second_round)

        assert second_round.status == "complete"

        playoff_entries = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == playoff_brackets.id)
        ).all()
        assert len(playoff_entries) == 24
        seeds = sorted(entry.seed for entry in playoff_entries if entry.seed is not None)
        assert seeds == list(range(1, 25))
        assert len(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == final_bracket.id)).all()
        ) == 60
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Bracket repair and seed collision fixes
# ---------------------------------------------------------------------------

def test_repair_stuck_bracket_stage_reassigns_wildcard_seeds() -> None:
    """Repair should fix duplicate wildcard seeds on the 64-team Final Bracket."""
    seed_database()
    db = SessionLocal()
    try:
        tournament = db.scalar(select(Tournament).where(Tournament.name == "World Cup"))
        bracket_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.name == "Final Bracket",
            )
        )
        if bracket_stage is None:
            return
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == bracket_stage.id)).all()
        if len(entries) < 64:
            return

        for entry in entries[:4]:
            entry.seed = 16
        db.flush()

        assert repair_stuck_bracket_stages(db)
        db.commit()

        db.refresh(bracket_stage)
        seeds = [
            entry.seed
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == bracket_stage.id)).all()
        ]
        # Plain: verify expected outcome
        assert Counter(seeds)[16] == 1
        assert sorted(seeds)[-4:] == [61, 62, 63, 64]
        assert bracket_stage.status == "pending"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Pairing helpers — interweave and play-in
# ---------------------------------------------------------------------------

class _FakeEntry:
    def __init__(self, team_id: int, group_id: int) -> None:
        self.team_id = team_id
        self.group_id = group_id


class _FakeTeam:
    def __init__(self, team_id: int, label: str) -> None:
        self.id = team_id
        self.name = label


def test_cross_pool_interweave_pairs_a1_with_b8() -> None:
    """Interweave seeding should pair pool A first place against pool B last place."""
    selected = [
        (_FakeEntry(1, 10), 1),
        (_FakeEntry(2, 10), 2),
        (_FakeEntry(9, 20), 1),
        (_FakeEntry(10, 20), 2),
    ]
    seed_map = cross_pool_interweave_seed_map(selected)  # type: ignore[arg-type]
    # Plain: verify expected outcome
    assert seed_map[1] == 1
    assert seed_map[10] == 4
    assert seed_map[2] == 2
    assert seed_map[9] == 3

    teams = [_FakeTeam(team_id, f"T{team_id}") for team_id in sorted(seed_map, key=seed_map.get)]  # type: ignore[arg-type]
    pairings = standard_bracket_pairings(teams)  # type: ignore[arg-type]
    # Plain: verify expected outcome
    assert pairings[0] == (teams[0], teams[-1])
    assert {pairings[0][0].id, pairings[0][1].id} == {1, 10}


def test_pool_partner_places_each_pair_of_pools_in_its_own_tree_region() -> None:
    selected = [
        (_FakeEntry(group_index * 10 + rank, group_index), rank)
        for group_index in range(4)
        for rank in range(1, 5)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="POOL_PARTNER")  # type: ignore[arg-type]
    teams_by_id = {
        entry.team_id: _FakeTeam(entry.team_id, f"{entry.group_id}:{rank}")
        for entry, rank in selected
    }
    seed_to_label = {
        seed_map[entry.team_id]: f"{entry.group_id}:{rank}"
        for entry, rank in selected
    }
    ordered_teams = [teams_by_id[team_id] for team_id, _ in sorted(seed_map.items(), key=lambda row: row[1])]
    first_round = locked_bracket_pairings(ordered_teams)  # type: ignore[arg-type]
    labels = [{seed_to_label[seed_map[home.id]], seed_to_label[seed_map[away.id]]} for home, away in first_round]
    assert {"0:1", "1:4"} in labels
    assert {"1:1", "0:4"} in labels
    assert {"2:1", "3:4"} in labels
    assert {"3:1", "2:4"} in labels


def test_pool_avoid_four_pool_top_four_matches_specified_first_round() -> None:
    selected = [
        (_FakeEntry(group_index * 10 + rank, group_index), rank)
        for group_index in range(4)
        for rank in range(1, 5)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="POOL_AVOID")  # type: ignore[arg-type]
    teams_by_id = {
        entry.team_id: _FakeTeam(entry.team_id, f"{entry.group_id}:{rank}")
        for entry, rank in selected
    }
    seed_to_label = {
        seed_map[entry.team_id]: f"{entry.group_id}:{rank}"
        for entry, rank in selected
    }
    ordered_teams = [teams_by_id[team_id] for team_id, _ in sorted(seed_map.items(), key=lambda row: row[1])]
    first_round = locked_bracket_pairings(ordered_teams)  # type: ignore[arg-type]
    pairings = [(seed_to_label[seed_map[home.id]], seed_to_label[seed_map[away.id]]) for home, away in first_round]
    assert pairings == [
        ("0:1", "2:4"),
        ("3:2", "1:3"),
        ("1:1", "3:4"),
        ("2:2", "0:3"),
        ("2:1", "0:4"),
        ("1:2", "3:3"),
        ("3:1", "1:4"),
        ("0:2", "2:3"),
    ]
    r1_winners = [min(pair, key=lambda label: int(label.split(":")[1])) for pair in pairings]
    quarterfinals = list(zip(r1_winners[::2], r1_winners[1::2]))
    assert quarterfinals == [
        ("0:1", "3:2"),
        ("1:1", "2:2"),
        ("2:1", "1:2"),
        ("3:1", "0:2"),
    ]
    semifinal_winners = [min(pair, key=lambda label: int(label.split(":")[1])) for pair in quarterfinals]
    assert list(zip(semifinal_winners[::2], semifinal_winners[1::2])) == [
        ("0:1", "1:1"),
        ("2:1", "3:1"),
    ]


def test_pool_avoid_eight_pool_tree_matches_round_of_32_and_quarterfinal_spec() -> None:
    selected = [
        (_FakeEntry(group_index * 10 + rank, group_index), rank)
        for group_index in range(8)
        for rank in range(1, 5)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="POOL_AVOID")  # type: ignore[arg-type]
    team_by_id = {
        entry.team_id: _FakeTeam(entry.team_id, f"{chr(ord('A') + entry.group_id)}{rank}")
        for entry, rank in selected
    }
    label_by_id = {team_id: team.name for team_id, team in team_by_id.items()}
    ordered_teams = [team_by_id[team_id] for team_id, _ in sorted(seed_map.items(), key=lambda row: row[1])]
    first_round = locked_bracket_pairings(ordered_teams)  # type: ignore[arg-type]
    first_round_labels = [(home.name, away.name) for home, away in first_round]
    assert first_round_labels == [
        ("A1", "G4"), ("E2", "H3"), ("B1", "D4"), ("F2", "C3"),
        ("C1", "E4"), ("G2", "F3"), ("D1", "B4"), ("H2", "A3"),
        ("E1", "C4"), ("A2", "D3"), ("F1", "H4"), ("B2", "G3"),
        ("G1", "A4"), ("C2", "B3"), ("H1", "F4"), ("D2", "E3"),
    ]
    r16_winners = [
        label_by_id[min((home.id, away.id), key=lambda team_id: seed_map[team_id])]
        for home, away in first_round
    ]
    assert list(zip(r16_winners[::2], r16_winners[1::2])) == [
        ("A1", "E2"), ("B1", "F2"), ("C1", "G2"), ("D1", "H2"),
        ("E1", "A2"), ("F1", "B2"), ("G1", "C2"), ("H1", "D2"),
    ]
    r16_round_winners = [
        min(pair, key=lambda label: next(seed for team_id, seed in seed_map.items() if label_by_id[team_id] == label))
        for pair in zip(r16_winners[::2], r16_winners[1::2])
    ]
    assert list(zip(r16_round_winners[::2], r16_round_winners[1::2])) == [
        ("A1", "B1"), ("C1", "D1"), ("E1", "F1"), ("G1", "H1"),
    ]


def test_pool_avoid_four_pool_top_eight_pairs_best_with_worst() -> None:
    """A 32-team pool-avoid bracket pairs 1 vs 8, 2 vs 7, 3 vs 6, and 4 vs 5."""
    selected = [
        (_FakeEntry(group_index * 10 + rank, group_index), rank)
        for group_index in range(4)
        for rank in range(1, 9)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="POOL_AVOID")  # type: ignore[arg-type]
    label_by_id = {
        entry.team_id: f"{chr(ord('A') + entry.group_id)}{rank}"
        for entry, rank in selected
    }
    ordered_teams = [
        _FakeTeam(team_id, label_by_id[team_id])
        for team_id, _ in sorted(seed_map.items(), key=lambda row: row[1])
    ]
    first_round = locked_bracket_pairings(ordered_teams)  # type: ignore[arg-type]
    place_pairs = []
    for home, away in first_round:
        home_label = label_by_id[home.id]
        away_label = label_by_id[away.id]
        assert home_label[0] != away_label[0]
        place_pairs.append(frozenset((int(home_label[1:]), int(away_label[1:]))))
    assert sorted(place_pairs, key=lambda pair: min(pair)) == (
        [frozenset((1, 8))] * 4
        + [frozenset((2, 7))] * 4
        + [frozenset((3, 6))] * 4
        + [frozenset((4, 5))] * 4
    )
    # Pool avoid splits the partner halves. The first four games are
    # A1-D8, B4-C5, D2-A7, C3-B6, not four games from one pool pair.
    assert [(label_by_id[home.id], label_by_id[away.id]) for home, away in first_round] == [
        ("A1", "D8"), ("B4", "C5"), ("D2", "A7"), ("C3", "B6"),
        ("D1", "A8"), ("C4", "B5"), ("A2", "D7"), ("B3", "C6"),
        ("B1", "C8"), ("A4", "D5"), ("C2", "B7"), ("D3", "A6"),
        ("C1", "B8"), ("D4", "A5"), ("B2", "C7"), ("A3", "D6"),
    ]

    winners = [
        min((home.name, away.name), key=lambda label: int(label[1:]))
        for home, away in first_round
    ]
    second_round = [
        frozenset((int(left[1:]), int(right[1:])))
        for left, right in zip(winners[::2], winners[1::2])
    ]
    assert second_round == [frozenset((1, 4)), frozenset((2, 3))] * 4
    round_number = 2
    while len(winners) > 1 and round_number < 4:
        next_winners = []
        for left, right in zip(winners[::2], winners[1::2]):
            assert left[0] != right[0]
            next_winners.append(min((left, right), key=lambda label: int(label[1:])))
        winners = next_winners
        round_number += 1


def test_same_pool_non_power_of_two_advancers_get_top_seed_byes() -> None:
    selected = [
        (_FakeEntry(group_index * 10 + rank, group_index), rank)
        for group_index in range(2)
        for rank in range(1, 4)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="SAME_POOL")  # type: ignore[arg-type]
    assert {team_id for team_id, seed in seed_map.items() if seed <= 2} == {1, 11}
    assert {seed_map[2], seed_map[3]} == {3, 6}
    assert {seed_map[12], seed_map[13]} == {4, 5}


def test_play_in_pairings_and_quarterfinal_merge() -> None:
    """Play-in pairings and quarterfinal merges should match bye teams with play-in winners."""
    class Entry:
        def __init__(self, seed: int, team_id: int) -> None:
            self.seed = seed
            self.team_id = team_id

    entries = [Entry(seed, seed) for seed in range(1, 13)]
    teams_by_id = {_FakeTeam(team_id, f"T{team_id}").id: _FakeTeam(team_id, f"T{team_id}") for team_id in range(1, 13)}

    play_in = play_in_first_round_pairings(entries, teams_by_id, play_in_byes=4)  # type: ignore[arg-type]
    # Plain: verify expected outcome
    assert len(play_in) == 4
    assert {play_in[0][0].id, play_in[0][1].id} == {5, 12}

    bye_teams = [teams_by_id[seed] for seed in range(1, 5)]
    winners = [teams_by_id[8], teams_by_id[9], teams_by_id[10], teams_by_id[11]]
    qf = play_in_quarterfinal_pairings(bye_teams, winners)
    # Plain: verify expected outcome
    assert qf == [(bye_teams[0], winners[0]), (bye_teams[1], winners[1]), (bye_teams[2], winners[2]), (bye_teams[3], winners[3])]


def test_cross_group_play_in_pairings() -> None:
    """Euro play-in should pair middle ranks vs mirrored bottom ranks across groups."""
    class Entry:
        def __init__(self, seed: int, team_id: int, group_id: int) -> None:
            self.seed = seed
            self.team_id = team_id
            self.group_id = group_id

    group_a, group_b = 1, 2
    entries: list[Entry] = []
    for rank in range(5, 13):
        entries.append(Entry(rank, rank, group_a))
        entries.append(Entry(rank, 100 + rank, group_b))
    teams_by_id = {
        team_id: _FakeTeam(team_id, f"T{team_id}")
        for team_id in list(range(5, 13)) + list(range(105, 113))
    }

    pairings = cross_group_play_in_pairings(
        entries,  # type: ignore[arg-type]
        teams_by_id,  # type: ignore[arg-type]
        middle_ranks=[5, 6, 7, 8],
        bottom_ranks=[9, 10, 11, 12],
    )
    assert len(pairings) == 8
    assert {pairings[0][0].id, pairings[0][1].id} == {5, 112}
    assert {pairings[1][0].id, pairings[1][1].id} == {105, 12}
    assert {pairings[2][0].id, pairings[2][1].id} == {6, 111}


def test_africa_cup_cross_group_pairs_1a_vs_8b() -> None:
    """Africa Cup R1 should pair 1a/8b … 1b/8a using pool letters from config."""
    class Entry:
        def __init__(self, seed: int, team_id: int) -> None:
            self.seed = seed
            self.team_id = team_id
            self.group_id = None

    # Team ids encode pool letter + rank: A1=101 … A8=108, B1=201 … B8=208.
    entries = [Entry(rank, 100 + rank) for rank in range(1, 9)]
    entries += [Entry(rank, 200 + rank) for rank in range(1, 9)]
    teams_by_id = {
        team_id: _FakeTeam(team_id, f"T{team_id}")
        for team_id in [100 + rank for rank in range(1, 9)] + [200 + rank for rank in range(1, 9)]
    }
    pool_groups = {100 + rank: "A" for rank in range(1, 9)}
    pool_groups.update({200 + rank: "B" for rank in range(1, 9)})

    pairings = cross_group_play_in_pairings(
        entries,  # type: ignore[arg-type]
        teams_by_id,  # type: ignore[arg-type]
        middle_ranks=[1, 2, 3, 4],
        bottom_ranks=[5, 6, 7, 8],
        pool_groups=pool_groups,
    )
    assert len(pairings) == 8
    # Host order: 1a vs 8b, 1b vs 8a, 2a vs 7b, 2b vs 7a, …
    assert [pairing[0].id for pairing in pairings] == [101, 201, 102, 202, 103, 203, 104, 204]
    assert [pairing[1].id for pairing in pairings] == [208, 108, 207, 107, 206, 106, 205, 105]
    assert {pairings[0][0].id, pairings[0][1].id} == {101, 208}  # 1a vs 8b
    assert {pairings[-1][0].id, pairings[-1][1].id} == {204, 105}  # 4b vs 5a
    assert {pairings[1][0].id, pairings[1][1].id} == {201, 108}  # 1b vs 8a


def test_commit_preserves_play_in_double_elim_progress() -> None:
    """Play-in bye slots must not trigger repair reset after sim commit."""
    from backend.creation import create_tournament_from_payload
    from backend.models import Team

    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Commit Play-In Bracket",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 24,
                            "seeded": True,
                            "default_games": 1,
                            "play_in_byes": 8,
                            "winners_seeds": 16,
                            "entry_by_finish": {
                                str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)
                            },
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()

        simulate_bracket_round(db, stage.id, write_logs=False)
        game_count = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id).count()
        # Plain: verify expected outcome
        assert game_count > 0
        assert db.get(TournamentStage, stage.id).status == "in_progress"

        commit_simulation(db)

        db.refresh(stage)
        persisted_games = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id).count()
        # Plain: verify expected outcome
        assert stage.status == "in_progress"
        assert persisted_games == game_count
        assert not repair_stuck_bracket_stages(db)
    finally:
        db.close()
        reset_database()
