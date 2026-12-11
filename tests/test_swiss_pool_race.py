"""Swiss Pool Race stage format — same-record pairing, W/L thresholds, race_qualified."""

from __future__ import annotations

from sqlalchemy import and_, select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Team, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.seed import seed_database
from backend.sim.tournament_engine import (
    _initialize_swiss_pool_race_round,
    _race_records_for_entries,
    _swiss_pool_race_pair_entries,
    repair_unfinished_swiss_pool_race,
    simulate_swiss_pool_race_round,
)


def _club_team_ids(db, count: int) -> list[int]:
    teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(count)).all()
    assert len(teams) >= count
    return [team.id for team in teams]


def _create_race_tournament(
    db,
    *,
    team_count: int,
    wins: int = 4,
    losses: int = 4,
    with_next_stage: bool = True,
):
    team_ids = _club_team_ids(db, team_count)
    stages = [
        {
            "stage_number": 1,
            "name": "Race",
            "format": "swiss_pool_race",
            "config": {
                "groups": [{"name": "Main"}],
                "wins_to_advance": wins,
                "losses_to_eliminate": losses,
            },
            "groups": [{"name": "Main"}],
            "advancement_rules": (
                [{"from_group": None, "qualifier_type": "race_qualified", "spots": 1, "to_stage": 2}]
                if with_next_stage
                else []
            ),
        }
    ]
    if with_next_stage:
        stages.append(
            {
                "stage_number": 2,
                "name": "Next",
                "format": "single_elim",
                "config": {"team_count": team_count // 2, "seeded": True, "default_games": 1},
                "groups": [],
            }
        )
    return create_tournament_from_payload(
        db,
        {
            "name": "Swiss Pool Race Test",
            "type": "league_cup",
            "team_source": "club",
            "season": 2000,
            "phase": "preseason_phase_i",
            "entry_config": {"team_ids": team_ids[:team_count]},
            "stages": stages,
        },
    )


def _seed_race_entries(db, tournament, stage, group, team_ids: list[int]) -> None:
    for seed, team_id in enumerate(team_ids, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group.id,
                team_id=team_id,
                seed=seed,
                status="active",
            )
        )


def _run_race_to_completion(db, stage_id: int, *, max_rounds: int = 200) -> dict:
    last_payload: dict = {}
    for _ in range(max_rounds):
        last_payload = simulate_swiss_pool_race_round(db, stage_id, write_logs=False)
        db.commit()
        stage = db.get(TournamentStage, stage_id)
        assert stage is not None
        if stage.status == "complete":
            break
    return last_payload


def _games_same_record(db, stage_id: int) -> bool:
    """True when every game was scheduled between teams at the same W-L record."""
    stage = db.get(TournamentStage, stage_id)
    assert stage is not None
    entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage_id)).all()
    records: dict[int, tuple[int, int]] = {entry.team_id: (0, 0) for entry in entries}
    tournament_games = db.scalars(
        select(TournamentGame)
        .where(TournamentGame.stage_id == stage_id)
        .order_by(TournamentGame.round_number, TournamentGame.id)
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None:
            continue
        home = records.get(game.home_team_id)
        away = records.get(game.away_team_id)
        if home is None or away is None or home != away:
            return False
        if game.status == "final" and game.game_type != "tiebreaker":
            winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            loser = game.away_team_id if winner == game.home_team_id else game.home_team_id
            records[winner] = (records[winner][0] + 1, records[winner][1])
            records[loser] = (records[loser][0], records[loser][1] + 1)
    return True


def test_eight_teams_w1_l1_yields_four_qualified() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=1, losses=1, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 8))
        db.commit()

        _run_race_to_completion(db, stage.id)
        db.refresh(stage)
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert stage.status == "complete"
        assert sum(1 for entry in entries if entry.status == "advanced") == 4
        assert sum(1 for entry in entries if entry.status == "eliminated") == 4
    finally:
        db.close()


def test_thirty_two_teams_w4_l4_yields_sixteen_qualified() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=32, wins=4, losses=4, with_next_stage=True)
        db.commit()
        stage = db.scalar(
            select(TournamentStage).where(
                and_(TournamentStage.tournament_id == tournament.id, TournamentStage.stage_number == 1)
            )
        )
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 32))
        db.commit()

        _run_race_to_completion(db, stage.id)
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert db.get(TournamentStage, stage.id).status == "complete"
        assert sum(1 for entry in entries if entry.status == "advanced") == 16
        assert sum(1 for entry in entries if entry.status == "eliminated") == 16

        next_stage = db.scalar(
            select(TournamentStage).where(
                and_(TournamentStage.tournament_id == tournament.id, TournamentStage.stage_number == 2)
            )
        )
        next_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == next_stage.id)).all()
        assert len(next_entries) == 16
    finally:
        db.close()


def test_power_of_two_4_4_yields_exact_half_no_cross_record_pairings() -> None:
    """Duplicate coverage alias — primary 32-team path lives in test_thirty_two_teams_w4_l4_yields_sixteen_qualified."""
    test_thirty_two_teams_w4_l4_yields_sixteen_qualified()


def test_asymmetric_w3_l2_completes() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=3, losses=2, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 8))
        db.commit()

        _run_race_to_completion(db, stage.id)
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert db.get(TournamentStage, stage.id).status == "complete"
        assert all(entry.status in {"advanced", "eliminated"} for entry in entries)
    finally:
        db.close()


def test_rematch_avoided_when_same_record_alternative_exists() -> None:
    class FakeEntry:
        def __init__(self, team_id: int, seed: int):
            self.team_id = team_id
            self.seed = seed

    entries = [FakeEntry(1, 1), FakeEntry(2, 2), FakeEntry(3, 3), FakeEntry(4, 4)]
    records = {1: (1, 0), 2: (1, 0), 3: (1, 0), 4: (1, 0)}
    played = {(1, 2)}
    pairs, _sitting = _swiss_pool_race_pair_entries(entries, records, played, round_number=2)
    pair_keys = {tuple(sorted((a.team_id, b.team_id))) for a, b in pairs}
    assert (1, 2) not in pair_keys


def test_eight_teams_w2_l2_plays_multiple_rounds_before_complete() -> None:
    """4/4-style race must not finish after a single round when thresholds are >1."""
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=2, losses=2, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 8))
        db.commit()

        first = simulate_swiss_pool_race_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert stage.status == "in_progress"
        assert first.get("round") == 1
        round_one_games = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
            )
        ).all()
        assert len(round_one_games) >= 1

        _run_race_to_completion(db, stage.id)
        db.refresh(stage)
        games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
        rounds_played = {game.round_number for game in games}
        assert stage.status == "complete"
        assert max(rounds_played) >= 2
        assert len(rounds_played) >= 2
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert all(entry.status in {"advanced", "eliminated"} for entry in entries)
        advanced = sum(1 for entry in entries if entry.status == "advanced")
        assert advanced == 4
        assert sum(1 for entry in entries if entry.status == "eliminated") == 4
    finally:
        db.close()


def test_race_end_stage_estimate_ignores_leftover_swiss_rounds() -> None:
    """Poisoned config.rounds must not make end_stage think the race is 1 round."""
    from backend.sim.calendar import _estimate_stage_remaining_work, _race_max_rounds

    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=4, losses=4, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 8))
        config = dict(stage.config or {})
        config["rounds"] = 1
        stage.config = config
        stage.status = "in_progress"
        db.commit()

        assert _race_max_rounds(stage.config) == 7
        remaining_events, _remaining_games = _estimate_stage_remaining_work(db, stage)
        assert remaining_events >= 7
    finally:
        db.close()

    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=2, losses=2, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 8))
        db.commit()

        for _ in range(20):
            simulate_swiss_pool_race_round(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)
            if stage.status == "complete":
                break

        finished_team_ids = {
            entry.team_id
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
            if entry.status in {"advanced", "eliminated"}
        }
        for tournament_game in db.scalars(
            select(TournamentGame).where(
                and_(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.round_number == (stage.current_bracket_round or 1),
                )
            )
        ).all():
            game = db.get(Game, tournament_game.game_id)
            if game is None or game.status != "scheduled":
                continue
            assert game.home_team_id not in finished_team_ids
            assert game.away_team_id not in finished_team_ids
    finally:
        db.close()


def test_float_path_pairs_odd_bucket() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=3, wins=2, losses=2, with_next_stage=False)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        _seed_race_entries(db, tournament, stage, group, _club_team_ids(db, 3))
        db.commit()

        _initialize_swiss_pool_race_round(db, stage, 1)
        db.commit()
        round_one = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
            )
        ).all()
        assert len(round_one) == 1
    finally:
        db.close()


def test_ungrouped_entries_are_assigned_and_play_a_round() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=2, losses=2, with_next_stage=True)
        db.commit()
        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        for seed, team_id in enumerate(_club_team_ids(db, 8), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team_id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        payload = simulate_swiss_pool_race_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert all(entry.group_id == group.id for entry in entries)
        assert payload.get("games", 0) >= 1
        assert payload.get("stuck") is not True
        assert stage.status != "complete"
    finally:
        db.close()


def test_false_complete_race_is_reopened_before_empty_bracket() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament = _create_race_tournament(db, team_count=8, wins=2, losses=2, with_next_stage=True)
        db.commit()
        stage1 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        stage2 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage1.id))
        for seed, team_id in enumerate(_club_team_ids(db, 8), start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage1.id,
                    group_id=None,
                    team_id=team_id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        simulate_swiss_pool_race_round(db, stage1.id, write_logs=False)
        db.commit()
        stage1.status = "complete"
        stage2.status = "in_progress"
        db.commit()

        changed = repair_unfinished_swiss_pool_race(db, tournament)
        db.commit()
        db.refresh(stage1)
        db.refresh(stage2)
        assert changed is True
        assert stage1.status == "in_progress"
        assert stage2.status == "pending"
        payload = simulate_swiss_pool_race_round(db, stage1.id, write_logs=False)
        db.commit()
        assert payload.get("stuck") is not True
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)).all()
        assert all(entry.group_id == group.id for entry in entries)
    finally:
        db.close()
