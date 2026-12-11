"""FILE GUIDE
This file checks every tournament stage format: pool play, swiss, single/double/
triple elimination, large brackets, play-in byes, and reseeding in winners and
losers brackets. It verifies scheduling, advancement, and bracket behavior end to end.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.seed import reset_database, seed_database
from backend.sim.tournament_engine import (
    _elimination_loss_limit,
    initialize_stage,
    simulate_bracket_round,
    simulate_pool_stage,
    simulate_swiss_round,
)


# ---------------------------------------------------------------------------
# Elimination loss limits by format
# ---------------------------------------------------------------------------

def test_elimination_loss_limits() -> None:
    """Single, double, and triple elim should eliminate after 1, 2, and 3 losses respectively."""
    # Plain: verify expected outcome
    assert _elimination_loss_limit("single_elim") == 1
    assert _elimination_loss_limit("double_elim") == 2
    assert _elimination_loss_limit("triple_elim") == 3


# ---------------------------------------------------------------------------
# Pool play and swiss scheduling
# ---------------------------------------------------------------------------

def test_single_group_pool_play_replaces_round_robin() -> None:
    """Single-table pool play schedules round one gradually instead of all at once."""
    reset_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Single Table",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Table",
                        "format": "pool_play",
                        "config": {"group_name": "Main Table", "games_per_pair": 1},
                        "groups": [{"name": "Main Table"}],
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
        games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
        # Plain: verify expected outcome
        assert len(games) == 0

        payload = simulate_pool_stage(db, stage.id, write_logs=False)
        db.commit()
        # Plain: verify expected outcome
        assert payload["round"] == 1
        round_one_games = db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
        ).all()
        # Plain: verify expected outcome
        assert len(round_one_games) == 2
        assert payload["round_complete"] is False
    finally:
        db.close()


def test_pool_round_one_spans_all_six_groups() -> None:
    """Round one of a six-group pool should schedule games in every group simultaneously."""
    reset_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all()
        group_names = [f"Group {chr(ord('A') + index)}" for index in range(6)]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Six Pool Cup",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Group Stage",
                        "format": "pool_play",
                        "config": {
                            "groups": [{"name": name} for name in group_names],
                            "games_per_pair": 1,
                        },
                        "groups": [{"name": name} for name in group_names],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
        # Plain: verify expected outcome
        assert len(groups) == 6

        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=groups[(seed - 1) % 6].id,
                    team_id=team.id,
                    seed=((seed - 1) % 4) + 1,
                    status="active",
                )
            )
        db.commit()

        initialize_stage(db, stage.id)
        db.commit()
        # Plain: verify expected outcome
        assert not db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()

        payload = simulate_pool_stage(db, stage.id, write_logs=False)
        db.commit()
        # Plain: verify expected outcome
        assert payload["round"] == 1

        round_one_games = db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
        ).all()
        # Plain: verify expected outcome
        assert len(round_one_games) == 12
        assert {game.round_number for game in round_one_games} == {1}
        assert len({game.group_id for game in round_one_games}) == 6

        other_round_games = db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id == stage.id, TournamentGame.round_number != 1)
        ).all()
        # Plain: verify expected outcome
        assert not other_round_games
    finally:
        db.close()


def test_swiss_stage_schedules_one_round_at_a_time() -> None:
    """Swiss format should schedule one round at a time."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Swiss Test",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "entry_config": {"team_ids": [team.id for team in teams]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Swiss",
                        "format": "swiss",
                        "config": {"groups": [{"name": "Swiss A"}], "rounds": 2},
                        "groups": [{"name": "Swiss A"}],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None

        for entry_team_id in [team.id for team in teams]:
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=entry_team_id,
                    seed=entry_team_id,
                    status="active",
                )
            )
        db.commit()

        payload = simulate_swiss_round(db, stage.id, write_logs=False)
        db.commit()
        # Plain: verify expected outcome
        assert payload["round"] == 1
        round_one_games = db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
        ).all()
        # Plain: verify expected outcome
        assert len(round_one_games) == 2
        assert payload["round_complete"] is False
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Bracket formats — single, double, triple elim
# ---------------------------------------------------------------------------

def test_triple_elim_tracks_three_losses() -> None:
    """Triple-elim bracket state should track multi-elim slot configuration after round one."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Triple Elim Test",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "entry_config": {"team_ids": [team.id for team in teams]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "triple_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        for seed, team in enumerate(teams, start=1):
            stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        # Plain: verify expected outcome
        assert stage.config.get("me_slots") is not None
        assert stage.config.get("me_state", {}).get("seeded") is True
        assert any(key.startswith("W-R1-M") for key in stage.config.get("series_wins", {}))
    finally:
        db.close()


def test_large_bracket_round_one_schedules_all_teams() -> None:
    """A 64-team double-elim bracket should schedule 32 winners-bracket games in round one."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(64)).all()
        # Plain: verify expected outcome
        assert len(teams) == 64

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Large Bracket Test",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {"team_count": 64, "seeded": True, "default_games": 7},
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
        db.commit()
        db.refresh(stage)

        round_one_games = db.scalars(
            select(TournamentGame).where(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1)
        ).all()
        series_wins = (stage.config or {}).get("series_wins") or {}
        round_one_slots = [slot for slot in series_wins if slot.startswith("W-R1-M")]

        assert len(round_one_slots) == 32
        assert len(round_one_games) == 32
    finally:
        db.close()


def test_four_team_double_elim_runs_to_champion() -> None:
    """A four-team double-elim bracket should run through winners, losers, and crown a champion."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Four Team Double Elim",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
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

        for _ in range(20):
            db.refresh(stage)
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()

        db.refresh(stage)
        # Plain: verify expected outcome
        assert stage.status == "complete"
        assert (stage.config or {}).get("me_state", {}).get("champion_team_id") is not None
        trees = {game.bracket_slot.split("-")[0] for game in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()}
        # Plain: verify expected outcome
        assert "W" in trees
        assert "L" in trees
    finally:
        db.close()


def test_sync_restores_falsely_eliminated_multi_elim_entries() -> None:
    """Entries marked eliminated without enough recorded losses must be restored to active.

    Bracket repairs can rewind results while entry statuses keep an earlier
    "eliminated" value; the entrants panel would then spoil or fabricate
    eliminations that never happened.
    """
    from backend.serializers import tournament_stage_payload
    from backend.sim.multi_elim_sim import sync_multi_elim_entry_statuses

    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Stale Elim Repair",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "preseason_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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

        # Play only winners round 1 — every loser has exactly 1 of 2 losses.
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert stage.status == "in_progress"
        loss_counts = (stage.config or {}).get("loss_counts") or {}
        one_loss_team_ids = {int(team_id) for team_id, losses in loss_counts.items() if losses == 1}
        assert one_loss_team_ids, "winners round 1 should have produced losers"

        # Corrupt statuses the way a rewound bracket leaves them.
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        for entry in entries:
            if entry.team_id in one_loss_team_ids:
                entry.status = "eliminated"
        db.commit()

        assert sync_multi_elim_entry_statuses(db)
        db.commit()

        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        # Plain: verify expected outcome — one recorded loss must not eliminate anyone.
        assert all(entry.status == "active" for entry in entries)

        # The serialized panel data always carries the authoritative loss count.
        payload = tournament_stage_payload(db, stage)
        panel_entries = payload["entries"]
        assert len(panel_entries) == 4
        for row in panel_entries:
            assert row["status"] == "active"
            expected_losses = 1 if row["team"]["id"] in one_loss_team_ids else 0
            assert row["bracket_losses"] == expected_losses

        # Finish the bracket — legitimate eliminations and the champion survive sync.
        for _ in range(20):
            db.refresh(stage)
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
        db.refresh(stage)
        assert stage.status == "complete"
        champion_id = (stage.config or {}).get("me_state", {}).get("champion_team_id")
        assert champion_id is not None

        sync_multi_elim_entry_statuses(db)
        db.commit()
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        statuses = {entry.team_id: entry.status for entry in entries}
        assert statuses[champion_id] == "champion"
        assert all(status == "eliminated" for team_id, status in statuses.items() if team_id != champion_id)
    finally:
        db.close()


def test_play_in_round_winners_marked_advanced_not_eliminated() -> None:
    """Euro-style BO7 play-in: series winners must be advanced; losers eliminated.

    advance_after_round=1 ends the single-elim stage after round 1 and copies
    winners into a later stage. The source-stage entries must show ADVANCED so
    the Bracket entrants panel does not paint every team ELIMINATED.
    """
    from backend.sim.tournament_engine import sync_advanced_entry_statuses

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Play-in Advanced Status",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Play-in",
                        "format": "single_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "advance_after_round": 1,
                        },
                        "groups": [],
                        "advancement_rules": [
                            {"from_group": None, "qualifier_type": "round_winners", "spots": 1, "to_stage": 2},
                        ],
                    },
                    {
                        "stage_number": 2,
                        "name": "Championship",
                        "format": "single_elim",
                        "config": {"team_count": 2, "seeded": True, "default_games": 1},
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        play_in = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        championship = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        assert play_in is not None and championship is not None
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=play_in.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        for _ in range(20):
            db.refresh(play_in)
            if play_in.status == "complete":
                break
            simulate_bracket_round(db, play_in.id, write_logs=False)
            db.commit()

        db.refresh(play_in)
        assert play_in.status == "complete"
        play_in_entries = db.scalars(
            select(TournamentEntry).where(TournamentEntry.stage_id == play_in.id)
        ).all()
        statuses = {entry.team_id: entry.status for entry in play_in_entries}
        advanced_ids = {team_id for team_id, status in statuses.items() if status == "advanced"}
        eliminated_ids = {team_id for team_id, status in statuses.items() if status == "eliminated"}
        # Plain: verify expected outcome — half advanced, half eliminated, none left active.
        assert len(advanced_ids) == 2
        assert len(eliminated_ids) == 2
        assert set(statuses.values()) == {"advanced", "eliminated"}

        championship_ids = {
            entry.team_id
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == championship.id)
            ).all()
        }
        assert championship_ids == advanced_ids

        # Corrupt winners back to eliminated the way the legacy finalize path did,
        # then confirm the repair restores ADVANCED from later-stage presence.
        for entry in play_in_entries:
            if entry.team_id in advanced_ids:
                entry.status = "eliminated"
        db.commit()
        assert sync_advanced_entry_statuses(db)
        db.commit()
        repaired = {
            entry.team_id: entry.status
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == play_in.id)
            ).all()
        }
        assert {team_id for team_id, status in repaired.items() if status == "advanced"} == advanced_ids
        assert {team_id for team_id, status in repaired.items() if status == "eliminated"} == eliminated_ids
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Play-in, split seeding, and reseeding
# ---------------------------------------------------------------------------

def test_split_seeded_double_elim_advances_first_wave_with_byes() -> None:
    """24-team split bracket (16 winners / 8 losers seeds) auto-advances top-seed byes."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Split Seed Double Elim",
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
                            "winners_seeds": 16,
                            "entry_by_finish": {str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)},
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
        db.refresh(stage)

        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert int(state.get("current_wave_index", 0)) >= 1
        slot_winners = state.get("slot_winners", {})
        # Plain: verify expected outcome
        assert all(f"W-R1-M{index}" in slot_winners for index in range(1, 9))
    finally:
        db.close()


def test_play_in_reseed_pairs_bye_teams_with_round_one_winners() -> None:
    """Top seeds that received byes should face play-in winners in winners R2, not each other."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Play-In Reseed Double Elim",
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
                            "entry_by_finish": {str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)},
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

        for _ in range(40):
            db.refresh(stage)
            if stage.status == "complete":
                break
            state = (stage.config or {}).get("me_state", {})
            slot_winners = state.get("slot_winners", {})
            if not all(f"W-R1-M{index}" in slot_winners for index in range(1, 17)):
                simulate_bracket_round(db, stage.id, write_logs=False)
                db.commit()
                continue
            break

        db.refresh(stage)
        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert state.get("play_in_reseed_applied") is True

        bye_winner_ids = {state["slot_winners"][f"W-R1-M{index}"] for index in range(1, 9)}
        play_in_winner_ids = {state["slot_winners"][f"W-R1-M{index}"] for index in range(9, 17)}
        slot_teams = state.get("slot_teams", {})
        for index in range(1, 9):
            team_a, team_b = slot_teams[f"W-R2-M{index}"]
            pair = {team_a, team_b}
            # Plain: verify expected outcome
            assert pair & bye_winner_ids
            assert pair & play_in_winner_ids
            assert not (pair <= bye_winner_ids)
            assert not (pair <= play_in_winner_ids)
    finally:
        db.close()


def test_play_in_winners_reseed_from_round_three() -> None:
    """Play-in handles WR2; winners R3+ still reseed 1vN by remaining seed."""
    from backend.sim.multi_elim_sim import _maybe_apply_winners_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all()
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Play-In Reseed R3 Test",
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
                            "entry_by_finish": {str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)},
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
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
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        for index in range(1, 9):
            slot_winners[f"W-R2-M{index}"] = teams[index - 1].id
        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert 3 in (state.get("winners_reseeded_rounds") or [])

        wr3 = state.get("slot_teams", {}).get("W-R3-M1", [None, None])
        # Plain: verify expected outcome
        assert wr3[0] is not None and wr3[1] is not None
        pair = {seed_by_team[wr3[0]], seed_by_team[wr3[1]]}
        # Plain: verify expected outcome
        assert pair == {1, 8}, pair

        wr3_second = state.get("slot_teams", {}).get("W-R3-M2", [None, None])
        # Plain: verify expected outcome
        assert {seed_by_team[wr3_second[0]], seed_by_team[wr3_second[1]]} == {2, 7}
    finally:
        db.close()


def test_six_team_pool_play_plays_full_round_robin_in_bulk() -> None:
    """Each team plays every opponent once (5 games) even when write_logs=False."""
    reset_database()
    db = SessionLocal()
    try:
        from backend.models import Game, Nation

        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(6)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Six Team Wildcard",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nation.id for nation in nations]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Wildcard Group",
                        "format": "pool_play",
                        "config": {
                            "groups": [{"name": "Wildcard Group"}],
                            "games_per_pair": 1,
                        },
                        "groups": [{"name": "Wildcard Group"}],
                    }
                ],
            },
        )
        from backend.sim.tournament_entries import assemble_tournament_entries

        assemble_tournament_entries(db, tournament)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        for _ in range(6):
            if stage.status == "complete":
                break
            simulate_pool_stage(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)

        assert stage.status == "complete"
        games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
        pool_games = [db.get(Game, tg.game_id) for tg in games]
        # Plain: verify expected outcome
        assert all(game.status == "final" for game in pool_games if game.game_type == "tournament")
        assert len([g for g in pool_games if g.game_type == "tournament"]) == 15

        from collections import Counter

        played = Counter()
        for game in pool_games:
            if game.game_type != "tournament" or game.status != "final":
                continue
            played[game.home_team_id] += 1
            played[game.away_team_id] += 1
        # Plain: verify expected outcome
        assert len(played) == 6
        assert all(count == 5 for count in played.values())
    finally:
        db.close()


def test_winners_reseed_pairs_highest_vs_lowest_after_round_one() -> None:
    """With reseed_each_round, winners R2 uses 1vN pairing instead of fixed-tree neighbors."""
    from backend.sim.multi_elim_sim import _maybe_apply_winners_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Reseed Bracket Test",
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
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        for index in range(1, 5):
            slot_winners[f"W-R1-M{index}"] = teams[index - 1].id
        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert 2 in (state.get("winners_reseeded_rounds") or [])

        wr2 = state.get("slot_teams", {}).get("W-R2-M1", [None, None])
        # Plain: verify expected outcome
        assert wr2[0] is not None and wr2[1] is not None
        pair = {seed_by_team[wr2[0]], seed_by_team[wr2[1]]}
        # Plain: verify expected outcome
        assert pair == {1, 4}, pair

        wr2_second = state.get("slot_teams", {}).get("W-R2-M2", [None, None])
        # Plain: verify expected outcome
        assert {seed_by_team[wr2_second[0]], seed_by_team[wr2_second[1]]} == {2, 3}
    finally:
        db.close()


def test_losers_reseed_pairs_highest_vs_lowest_after_winners_round_one() -> None:
    """With reseed_each_round, losers R1 uses 1vN pairing instead of fixed-tree neighbors."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Losers Reseed Bracket Test",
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
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        wr1_matchups = [
            (teams[0].id, teams[7].id, teams[7].id),
            (teams[1].id, teams[6].id, teams[6].id),
            (teams[2].id, teams[5].id, teams[5].id),
            (teams[3].id, teams[4].id, teams[4].id),
        ]
        for index, (team_a, team_b, winner_id) in enumerate(wr1_matchups, start=1):
            slot_key = f"W-R1-M{index}"
            slot_teams[slot_key] = [team_a, team_b]
            slot_winners[slot_key] = winner_id

        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert "L-R1" in (state.get("losers_reseeded_rounds") or [])

        lr1_first = state.get("slot_teams", {}).get("L-R1-M1", [None, None])
        # Plain: verify expected outcome
        assert lr1_first[0] is not None and lr1_first[1] is not None
        assert {seed_by_team[lr1_first[0]], seed_by_team[lr1_first[1]]} == {1, 4}

        lr1_second = state.get("slot_teams", {}).get("L-R1-M2", [None, None])
        # Plain: verify expected outcome
        assert {seed_by_team[lr1_second[0]], seed_by_team[lr1_second[1]]} == {2, 3}
    finally:
        db.close()


def test_losers_reseed_pairs_highest_vs_lowest_in_round_two() -> None:
    """Losers R2 merges L-R1 winners with W-R2 drops using 1vN reseed across all four teams."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Losers R2 Reseed Test",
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
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        # Plain: verify expected outcome
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        wr1_matchups = [
            (teams[0].id, teams[7].id, teams[7].id),
            (teams[1].id, teams[6].id, teams[6].id),
            (teams[2].id, teams[5].id, teams[5].id),
            (teams[3].id, teams[4].id, teams[4].id),
        ]
        for index, (team_a, team_b, winner_id) in enumerate(wr1_matchups, start=1):
            slot_key = f"W-R1-M{index}"
            slot_teams[slot_key] = [team_a, team_b]
            slot_winners[slot_key] = winner_id

        slot_teams["L-R1-M1"] = [teams[0].id, teams[3].id]
        slot_winners["L-R1-M1"] = teams[0].id
        slot_teams["L-R1-M2"] = [teams[1].id, teams[2].id]
        slot_winners["L-R1-M2"] = teams[1].id

        wr2_matchups = [
            (teams[6].id, teams[5].id, teams[6].id),
            (teams[4].id, teams[3].id, teams[4].id),
        ]
        for index, (team_a, team_b, winner_id) in enumerate(wr2_matchups, start=1):
            slot_key = f"W-R2-M{index}"
            slot_teams[slot_key] = [team_a, team_b]
            slot_winners[slot_key] = winner_id

        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        # Plain: verify expected outcome
        assert "L-R2" in (state.get("losers_reseeded_rounds") or [])

        lr2_first = state.get("slot_teams", {}).get("L-R2-M1", [None, None])
        # Plain: verify expected outcome
        assert lr2_first[0] is not None and lr2_first[1] is not None
        assert {seed_by_team[lr2_first[0]], seed_by_team[lr2_first[1]]} == {1, 6}

        lr2_second = state.get("slot_teams", {}).get("L-R2-M2", [None, None])
        # Plain: verify expected outcome
        assert {seed_by_team[lr2_second[0]], seed_by_team[lr2_second[1]]} == {2, 4}
    finally:
        db.close()


def test_play_in_losers_r2_reseed_euro_style() -> None:
    """Euro-style play-in: L-R2 bye slots get lone W-R2 drops; play-in side reseeds 1vN."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Euro Play-In Losers R2",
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
                                str(rank): ("winners" if rank <= 8 else "losers")
                                for rank in range(1, 13)
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        for index in range(5, 9):
            team_a = teams[index + 7]
            team_b = teams[index + 15]
            winner_id = team_a.id
            slot_key = f"L-R1-M{index}"
            slot_teams[slot_key] = [team_a.id, team_b.id]
            slot_winners[slot_key] = winner_id

        for index in range(1, 9):
            team_a = teams[index - 1]
            team_b = teams[24 - index]
            winner_id = team_a.id
            slot_key = f"W-R2-M{index}"
            slot_teams[slot_key] = [team_a.id, team_b.id]
            slot_winners[slot_key] = winner_id

        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert "L-R2" in (state.get("losers_reseeded_rounds") or [])

        bye_slot = state.get("slot_teams", {}).get("L-R2-M1", [None, None])
        assert bye_slot[0] is not None
        assert bye_slot[1] is None
        assert seed_by_team[bye_slot[0]] == 24

        play_in_slot = state.get("slot_teams", {}).get("L-R2-M5", [None, None])
        assert play_in_slot[0] is not None and play_in_slot[1] is not None
        assert {seed_by_team[play_in_slot[0]], seed_by_team[play_in_slot[1]]} == {13, 20}
    finally:
        db.close()


def test_euro_stage3_split_entry_seeds_winners_and_losers() -> None:
    """16-team Euro stage 3: seeds 1-8 open in winners, seeds 9-16 open in losers."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(16)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Euro Stage 3 Split Entry",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Championship Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 16,
                            "seeded": True,
                            "default_games": 1,
                            "winners_seeds": 8,
                            "entry_by_finish": {
                                str(rank): "winners" for rank in range(1, 5)
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        config = stage.config or {}
        state = config.get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        loss_counts = config.get("loss_counts") or {}

        winners_placed = {
            team_id
            for slot_key, pair in slot_teams.items()
            if slot_key.startswith("W-R1-M")
            for team_id in pair
            if team_id is not None
        }
        losers_placed = {
            team_id
            for slot_key, pair in slot_teams.items()
            if slot_key.startswith("L-R1-M")
            for team_id in pair
            if team_id is not None
        }
        assert {seed_by_team[team_id] for team_id in winners_placed} == set(range(1, 9))
        assert {seed_by_team[team_id] for team_id in losers_placed} == set(range(9, 17))
        assert all(int(loss_counts.get(str(team_id), 0)) == 1 for team_id in losers_placed)
        assert "L-R1" in (state.get("losers_reseeded_rounds") or [])

        # Wave 1: W-R1 byes. Wave 2+: W-R2 (8 winners) and L-R1 (8 losers) play.
        for _ in range(80):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        assert stage.status == "complete"
        champion_id = (stage.config or {}).get("me_state", {}).get("champion_team_id")
        assert champion_id is not None
        assert 2 in ((stage.config or {}).get("me_state", {}).get("winners_reseeded_rounds") or [])
    finally:
        db.close()


def test_split_entry_fifth_sixth_place_open_in_losers() -> None:
    """SIM-367: ranks 5–6 mapped to losers seat in L-R1 (asymmetric 4+2 and missing winners_seeds)."""
    import random

    from backend.sim.bracket_seeding import _split_bracket_seed_map, parse_bracket_seeding_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(6)).all())
        assert len(teams) == 6
        entry_by_finish = {
            "1": "winners",
            "2": "winners",
            "3": "winners",
            "4": "winners",
            "5": "losers",
            "6": "losers",
        }

        def _run(*, winners_seeds: int | None, label: str) -> None:
            config: dict = {
                "team_count": 6,
                "seeded": True,
                "default_games": 1,
                "entry_by_finish": entry_by_finish,
                "seeding": {
                    "initial": "split_bracket",
                    "reseed_each_round": True,
                    "reseed_metric": "entry_seed",
                },
            }
            if winners_seeds is not None:
                config["winners_seeds"] = winners_seeds
            tournament = create_tournament_from_payload(
                db,
                {
                    "name": f"SIM-367 {label}",
                    "type": "international",
                    "team_source": "club",
                    "season": 2000,
                    "phase": "intl_phase_i",
                    "stages": [
                        {
                            "stage_number": 1,
                            "name": "Bracket",
                            "format": "double_elim",
                            "config": config,
                            "groups": [],
                        }
                    ],
                },
            )
            db.commit()
            stage = db.scalar(
                select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
            )
            assert stage is not None
            selected: list[tuple[TournamentEntry, int]] = []
            for rank, team in enumerate(teams, start=1):
                entry = TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=None,
                    status="active",
                )
                db.add(entry)
                selected.append((entry, rank))
            db.flush()
            seeding = parse_bracket_seeding_config(config)
            seed_map = _split_bracket_seed_map(
                db,
                selected,
                config,
                start_seed=1,
                rng=random.Random(0),
                seeding=seeding,
            )
            for entry, _rank in selected:
                entry.seed = seed_map[entry.team_id]
            db.commit()

            initialize_stage(db, stage.id)
            db.commit()
            db.refresh(stage)

            assert int((stage.config or {}).get("winners_seeds") or 0) == 4, label
            state = (stage.config or {}).get("me_state") or {}
            slot_teams = state.get("slot_teams") or {}
            loss_counts = (stage.config or {}).get("loss_counts") or {}
            rank_by_team = {team.id: rank for rank, team in enumerate(teams, start=1)}
            wr1 = {
                tid
                for key, pair in slot_teams.items()
                if key.startswith("W-R1-")
                for tid in (pair or [])
                if tid
            }
            lr1 = {
                tid
                for key, pair in slot_teams.items()
                if key.startswith("L-R1-")
                for tid in (pair or [])
                if tid
            }
            assert sorted(rank_by_team[tid] for tid in wr1) == [1, 2, 3, 4], label
            assert sorted(rank_by_team[tid] for tid in lr1) == [5, 6], label
            for rank in (5, 6):
                team = teams[rank - 1]
                assert team.id not in wr1, label
                assert team.id in lr1, label
                assert int(loss_counts.get(str(team.id), 0)) == 1, label
                assert seed_map[team.id] > 4, label

        _run(winners_seeds=4, label="explicit winners_seeds")
        _run(winners_seeds=None, label="inferred winners_seeds")
    finally:
        db.close()


def test_triple_elim_three_band_entry_by_finish_seats_w_l1_l2() -> None:
    """SIM-362: TE split-entry maps finish paths to W / L1 / L2 with opening losses."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        assert len(teams) == 8
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "TE Three-Band Split Entry",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Championship Bracket",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "winners_seeds": 4,
                            "middle_seeds": 2,
                            "entry_by_finish": {
                                "1": "winners",
                                "2": "middle",
                                "3": "losers",
                                "4": "losers",
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                # Fixed-tree (no between-round reseed): three-band
                                # openers must survive rebuild; reseed+L2 openers is
                                # a follow-on edge case beyond SIM-362 seating.
                                "reseed_each_round": False,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        config = stage.config or {}
        state = config.get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        loss_counts = config.get("loss_counts") or {}

        winners_placed = {
            team_id
            for slot_key, pair in slot_teams.items()
            if slot_key.startswith("W-")
            for team_id in (pair or [])
            if team_id is not None
        }
        middle_placed = {
            team_id
            for slot_key, pair in slot_teams.items()
            if slot_key.startswith("L1-R1-")
            for team_id in (pair or [])
            if team_id is not None
        }
        losers_placed = {
            team_id
            for slot_key, pair in slot_teams.items()
            if slot_key.startswith("L2-R1-")
            for team_id in (pair or [])
            if team_id is not None
        }

        assert {seed_by_team[team_id] for team_id in winners_placed} == {1, 2, 3, 4}
        assert {seed_by_team[team_id] for team_id in middle_placed} == {5, 6}
        assert {seed_by_team[team_id] for team_id in losers_placed} == {7, 8}
        assert all(int(loss_counts.get(str(team_id), 0)) == 1 for team_id in middle_placed)
        assert all(int(loss_counts.get(str(team_id), 0)) == 2 for team_id in losers_placed)
        assert state.get("split_entry_losers_seeded") is True
        assert "L1-R1" in (state.get("losers_reseeded_rounds") or [])
        assert "L2-R1" in (state.get("losers_reseeded_rounds") or [])

        for _ in range(120):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        assert stage.status == "complete"
        champion_id = (stage.config or {}).get("me_state", {}).get("champion_team_id")
        assert champion_id is not None
    finally:
        db.close()


def test_euro_bracket_completes_without_stuck() -> None:
    """Full 24-team play-in double-elim bracket should sim to completion."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Euro Full Sim",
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
                                str(rank): ("winners" if rank <= 8 else "losers")
                                for rank in range(1, 13)
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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

        for iteration in range(250):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), f"stuck at iteration {iteration}: {result}"
        else:
            raise AssertionError(f"bracket did not complete: status={stage.status}")

        assert stage.status == "complete"
        champion_id = (stage.config or {}).get("me_state", {}).get("champion_team_id")
        assert champion_id is not None
    finally:
        db.close()


def test_repair_unblocks_play_in_euro_stuck_bracket() -> None:
    """Repair should backfill play-in losers reseeds and rewind to unfinished waves."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.sim.multi_elim_sim import (
        _maybe_apply_play_in_reseed,
        _maybe_apply_winners_round_reseed,
        ensure_multi_elim_config,
    )
    from backend.sim.tournament_engine import repair_stuck_bracket_stages

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Euro Repair",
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
                                str(rank): ("winners" if rank <= 8 else "losers")
                                for rank in range(1, 13)
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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
        db.commit()

        db.refresh(stage)
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        _maybe_apply_play_in_reseed(db, stage, blueprint, config)
        config = stage.config or {}
        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        for index in range(1, 9):
            teams_pair = slot_teams.get(f"W-R2-M{index}", [None, None])
            if teams_pair[0] is not None and teams_pair[1] is not None:
                slot_winners[f"W-R2-M{index}"] = teams_pair[0]

        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        for index in range(1, 5):
            teams_pair = slot_teams.get(f"W-R3-M{index}", [None, None])
            if teams_pair[0] is not None and teams_pair[1] is not None:
                slot_winners[f"W-R3-M{index}"] = teams_pair[0]

        state["current_wave_index"] = 2
        state["losers_reseeded_rounds"] = []
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        lr1_games = db.scalars(
            select(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot.like("L-R1%"),
            )
        ).all()
        assert not lr1_games

        assert repair_stuck_bracket_stages(db)
        db.commit()
        db.refresh(stage)
        repaired_state = (stage.config or {}).get("me_state", {})
        assert repaired_state.get("current_wave_index") == 1
        assert "L-R1" in (repaired_state.get("losers_reseeded_rounds") or [])
        assert repaired_state.get("slot_teams", {}).get("L-R1-M5") is not None

        for iteration in range(250):
            db.refresh(stage)
            if stage.status == "complete":
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), f"stuck after repair at {iteration}: {result}"
        else:
            raise AssertionError(f"bracket did not complete after repair: {stage.status}")

        assert stage.status == "complete"
    finally:
        db.close()


def test_world_cup_style_losers_reseed_pairs_1vN_after_winners_r1() -> None:
    """64-team World Cup-style bracket should reseed all L-R1 losers 1vN after W-R1."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(64)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup Losers R1 Reseed",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 64,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        losers: list[int] = []
        for index in range(1, 33):
            team_a_id = teams[index - 1].id
            team_b_id = teams[64 - index].id
            winner_id = team_b_id
            slot_key = f"W-R1-M{index}"
            slot_teams[slot_key] = [team_a_id, team_b_id]
            slot_winners[slot_key] = winner_id
            losers.append(team_a_id)

        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert "L-R1" in (state.get("losers_reseeded_rounds") or [])

        losers_sorted = sorted(losers, key=lambda team_id: seed_by_team[team_id])
        for match_index in range(1, 9):
            slot = state.get("slot_teams", {}).get(f"L-R1-M{match_index}", [None, None])
            assert slot[0] is not None and slot[1] is not None
            expected = {
                seed_by_team[losers_sorted[match_index - 1]],
                seed_by_team[losers_sorted[-match_index]],
            }
            assert {seed_by_team[slot[0]], seed_by_team[slot[1]]} == expected
    finally:
        db.close()


def test_world_cup_style_losers_reseed_pairs_1vN_in_round_two() -> None:
    """L-R2 should merge L-R1 survivors with W-R2 drops using 1vN reseed."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(64)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup Losers R2 Reseed",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 64,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        for index in range(1, 33):
            team_a_id = teams[index - 1].id
            team_b_id = teams[64 - index].id
            slot_key = f"W-R1-M{index}"
            slot_teams[slot_key] = [team_a_id, team_b_id]
            slot_winners[slot_key] = team_b_id

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        config = stage.config or {}
        state = config.get("me_state", {})
        slot_winners = state.get("slot_winners", {})
        slot_teams = state.get("slot_teams", {})

        for index in range(1, 17):
            lr_key = f"L-R1-M{index}"
            teams_in_slot = slot_teams.get(lr_key)
            assert teams_in_slot is not None
            slot_winners[lr_key] = teams_in_slot[0]

        for index in range(1, 17):
            team_a_id = teams[index - 1].id
            team_b_id = teams[32 - index].id
            slot_key = f"W-R2-M{index}"
            slot_teams[slot_key] = [team_a_id, team_b_id]
            slot_winners[slot_key] = team_b_id

        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert "L-R2" in (state.get("losers_reseeded_rounds") or [])

        pool_ids: list[int] = []
        for index in range(1, 17):
            pool_ids.append(slot_winners[f"L-R1-M{index}"])
        for index in range(1, 17):
            wr_slot = slot_teams[f"W-R2-M{index}"]
            loser_id = wr_slot[0] if wr_slot[1] == slot_winners[f"W-R2-M{index}"] else wr_slot[1]
            pool_ids.append(loser_id)
        pool_sorted = sorted(pool_ids, key=lambda team_id: seed_by_team[team_id])

        for match_index in range(1, 9):
            slot = state.get("slot_teams", {}).get(f"L-R2-M{match_index}", [None, None])
            assert slot[0] is not None and slot[1] is not None
            expected = {
                seed_by_team[pool_sorted[match_index - 1]],
                seed_by_team[pool_sorted[-match_index]],
            }
            assert {seed_by_team[slot[0]], seed_by_team[slot[1]]} == expected
    finally:
        db.close()


def test_losers_reseed_pairs_1vN_in_round_five() -> None:
    """L-R5 should pair L-R4 survivors 1vN by remaining seed."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(64)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup Losers R5 Reseed",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 64,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        l4_winner_seeds = [1, 11, 5, 4, 2, 25, 18, 45]
        for index, winner_seed in enumerate(l4_winner_seeds, start=1):
            winner = teams[winner_seed - 1]
            loser = teams[63 - index]
            slot_key = f"L-R4-M{index}"
            slot_teams[slot_key] = [winner.id, loser.id]
            slot_winners[slot_key] = winner.id

        state["losers_reseeded_rounds"] = ["L-R4"]

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}
        state = config.get("me_state", {})
        slot_teams = state.get("slot_teams", {})

        expected_pairings = [
            {1, 45},
            {2, 25},
            {4, 18},
            {5, 11},
        ]
        for index, expected in enumerate(expected_pairings, start=1):
            slot = slot_teams.get(f"L-R5-M{index}")
            assert slot is not None, f"L-R5-M{index} not set"
            actual = {seed_by_team[slot[0]], seed_by_team[slot[1]]}
            assert actual == expected, f"L-R5-M{index}: got {actual}, expected {expected}"

        assert "L-R5" in (state.get("losers_reseeded_rounds") or [])
    finally:
        db.close()


def test_losers_reseed_repairs_stale_fixed_tree_round_five() -> None:
    """Completed L-R5 fixed-tree results should be replaced with 1vN reseed pairings."""
    from backend.sim.multi_elim_sim import _maybe_apply_losers_round_reseed, ensure_multi_elim_config

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(64)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup Stale L-R5 Repair",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 64,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        l4_winner_seeds = [1, 11, 5, 4, 2, 25, 18, 45]
        for index, winner_seed in enumerate(l4_winner_seeds, start=1):
            winner = teams[winner_seed - 1]
            loser = teams[63 - index]
            slot_key = f"L-R4-M{index}"
            slot_teams[slot_key] = [winner.id, loser.id]
            slot_winners[slot_key] = winner.id

        # Simulate stale fixed-tree L-R5 results (adjacent-feeder style, not 1vN).
        stale_l5 = [
            (18, 1),
            (25, 11),
            (2, 45),
            (4, 5),
        ]
        for index, (seed_a, seed_b) in enumerate(stale_l5, start=1):
            team_a = teams[seed_a - 1].id
            team_b = teams[seed_b - 1].id
            slot_key = f"L-R5-M{index}"
            slot_teams[slot_key] = [team_a, team_b]
            slot_winners[slot_key] = team_a

        state["losers_reseeded_rounds"] = ["L-R4"]

        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}
        state = config.get("me_state", {})
        slot_teams = state.get("slot_teams", {})

        expected_pairings = [
            {1, 45},
            {2, 25},
            {4, 18},
            {5, 11},
        ]
        for index, expected in enumerate(expected_pairings, start=1):
            slot = slot_teams.get(f"L-R5-M{index}")
            assert slot is not None
            actual = {seed_by_team[slot[0]], seed_by_team[slot[1]]}
            assert actual == expected

        assert "L-R5" in (state.get("losers_reseeded_rounds") or [])
    finally:
        db.close()


def test_refresh_reseed_clears_stale_losers_winners() -> None:
    """Repair refresh should replace fixed-tree L-R1 winners with 1vN reseed pairings."""
    from backend.sim.multi_elim_sim import ensure_multi_elim_config, refresh_reseed_slot_teams

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(64)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Cup Stale Losers Repair",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 64,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})

        losers: list[int] = []
        for index in range(1, 33):
            team_a_id = teams[index - 1].id
            team_b_id = teams[64 - index].id
            slot_key = f"W-R1-M{index}"
            slot_teams[slot_key] = [team_a_id, team_b_id]
            slot_winners[slot_key] = team_b_id
            losers.append(team_a_id)

        for index in range(1, 17):
            slot_winners[f"L-R1-M{index}"] = losers[index - 1]

        state["losers_reseeded_rounds"] = ["L-R4"]
        from sqlalchemy.orm.attributes import flag_modified

        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)

        refresh_reseed_slot_teams(db, stage, blueprint, stage.config or {})
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert "L-R1" in (state.get("losers_reseeded_rounds") or [])
        assert "L-R4" not in (state.get("losers_reseeded_rounds") or [])

        losers_sorted = sorted(losers, key=lambda team_id: seed_by_team[team_id])
        slot = state.get("slot_teams", {}).get("L-R1-M1", [None, None])
        assert slot[0] is not None and slot[1] is not None
        assert {seed_by_team[slot[0]], seed_by_team[slot[1]]} == {
            seed_by_team[losers_sorted[0]],
            seed_by_team[losers_sorted[-1]],
        }
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Series handicap (higher seed starts the series up 1-0)
# ---------------------------------------------------------------------------

def test_single_elim_series_handicap_gives_higher_seed_head_start() -> None:
    """A BO7 final with higher_seed_series_handicap=1 starts 1-0; higher seed clinches at 3 real wins, lower needs 4."""
    from backend.models import Game

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Handicap Final",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Championship Final",
                        "format": "single_elim",
                        "config": {
                            "team_count": 2,
                            "seeded": True,
                            "default_games": 7,
                            "higher_seed_series_handicap": 1,
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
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

        higher_id, lower_id = teams[0].id, teams[1].id
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)
        wins = stage.config["series_wins"]["R1-M1"]
        # Plain: verify expected outcome — the higher seed starts the series up 1-0.
        assert wins[str(higher_id)] == 1
        assert wins[str(lower_id)] == 0
        assert stage.config["slot_meta"]["R1-M1"]["higher_seed_id"] == higher_id

        for _ in range(20):
            db.refresh(stage)
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()

        db.refresh(stage)
        # Plain: verify expected outcome — series ends at 4 total wins including the head start.
        assert stage.status == "complete"
        wins = stage.config["series_wins"]["R1-M1"]
        winner_key = max(wins, key=wins.get)
        loser_key = str(lower_id) if winner_key == str(higher_id) else str(higher_id)
        assert wins[winner_key] == 4
        assert wins[loser_key] <= 3

        real_wins: dict[str, int] = {}
        for tournament_game in db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all():
            game = db.get(Game, tournament_game.game_id)
            winner = str(game.home_team_id if game.home_score > game.away_score else game.away_team_id)
            real_wins[winner] = real_wins.get(winner, 0) + 1
        if winner_key == str(higher_id):
            # Plain: verify expected outcome — the higher seed only needed 3 game wins.
            assert real_wins[winner_key] == 3
        else:
            # Plain: verify expected outcome — the lower seed had to win 4 games.
            assert real_wins[winner_key] == 4

        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        statuses = {str(entry.team_id): entry.status for entry in entries}
        assert statuses[winner_key] == "champion"
        assert statuses[loser_key] == "eliminated"
    finally:
        db.close()
