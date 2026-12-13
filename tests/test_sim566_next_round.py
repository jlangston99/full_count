"""SIM-566: Sim to next round must finish the current wave/round, not one slate."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Game, Team, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import reset_database
from backend.sim.calendar import (
    _is_at_next_round_complete,
    advance_next_event,
    advance_to_season_milestone,
)
from backend.sim.multi_elim_sim import (
    _current_wave_slots,
    _me_state,
    _save_stage_config,
    _wave_complete,
    ensure_multi_elim_config,
)
from backend.sim.season_schedule import (
    activate_row,
    ensure_season_schedule,
    prepare_advance,
    schedule_rows,
)
from backend.sim.tournament_engine import initialize_stage, is_stage_round_complete, simulate_bracket_round
from backend.team_scope import club_team_clause


def _club_teams(db, count: int) -> list[Team]:
    teams = list(db.scalars(select(Team).where(club_team_clause()).order_by(Team.id).limit(count)).all())
    assert len(teams) == count
    return teams


def _activate_only_tournament(db, tournament: Tournament) -> CurrentSeasonState:
    """Park the season clock on this cup so next_round milestones can run."""
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    phase = tournament.phase or "intl_phase_i"
    for other in db.scalars(
        select(Tournament).where(
            Tournament.season == state.season,
            Tournament.id != tournament.id,
            Tournament.status != "complete",
        )
    ).all():
        if (other.phase or "") == phase or other.phase in {None, "", phase}:
            other.status = "complete"
    tournament.status = "in_progress"
    state.paused_for_review = False
    ensure_season_schedule(db, int(state.season), bind=True)
    row = next(
        (
            item
            for item in schedule_rows(db, int(state.season))
            if item.tournament_id == tournament.id
        ),
        None,
    )
    if row is not None:
        activate_row(state, row)
    else:
        state.current_phase = "event"
        prepare_advance(db, state)
    db.flush()
    return state


def _make_stage_cup(
    db,
    *,
    name: str,
    fmt: str,
    teams: list[Team],
    config: dict,
    phase: str = "intl_phase_i",
) -> tuple[Tournament, TournamentStage]:
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": name[:6].upper(),
            "type": "international",
            "team_source": "club",
            "season": state.season,
            "phase": phase,
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Bracket",
                    "format": fmt,
                    "config": config,
                    "groups": [],
                }
            ],
        },
    )
    db.flush()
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
    db.flush()
    initialize_stage(db, stage.id)
    _activate_only_tournament(db, tournament)
    db.commit()
    db.refresh(stage)
    return tournament, stage


def _make_pool_cup(db, teams: list[Team]) -> tuple[Tournament, TournamentStage]:
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "SIM-566 Pool Cup",
            "abbreviation": "S566P",
            "type": "international",
            "team_source": "club",
            "season": state.season,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Pool",
                    "format": "pool_play",
                    "config": {
                        "games_per_pair": 1,
                        "groups": [{"name": "Pool A", "team_ids": [team.id for team in teams]}],
                    },
                    "groups": [{"name": "Pool A"}],
                }
            ],
        },
    )
    db.flush()
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    initialize_stage(db, stage.id)
    _activate_only_tournament(db, tournament)
    db.commit()
    db.refresh(stage)
    return tournament, stage


def _starting_wave_slots(stage: TournamentStage) -> list[str]:
    config = stage.config or {}
    waves = config.get("me_waves") or []
    wave_index = int((config.get("me_state") or {}).get("current_wave_index", 0))
    if wave_index >= len(waves):
        return []
    return list(waves[wave_index])


def _live_two_team_slots(stage: TournamentStage, slots: list[str]) -> list[str]:
    state = (stage.config or {}).get("me_state") or {}
    slot_teams = state.get("slot_teams") or {}
    live: list[str] = []
    for slot_key in slots:
        pair = slot_teams.get(slot_key) or [None, None]
        if pair[0] is not None and pair[1] is not None:
            live.append(slot_key)
    return live


def _slot_game_count(db, stage_id: int, slot_key: str) -> int:
    return len(
        list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage_id,
                    TournamentGame.bracket_slot == slot_key,
                )
            )
        )
    )


def _pending_slot_games(db, stage_id: int, slot_key: str) -> int:
    pending = 0
    for row in db.scalars(
        select(TournamentGame).where(
            TournamentGame.stage_id == stage_id,
            TournamentGame.bracket_slot == slot_key,
        )
    ):
        game = db.get(Game, row.game_id)
        if game is not None and game.status != "final":
            pending += 1
    return pending


def test_wave_complete_keeps_live_two_team_series_incomplete_when_marked_unused() -> None:
    """A live best-of-3 series must keep the wave open even if compact-unused flags it."""
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 8)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 Unused Live Series",
            fmt="double_elim",
            teams=teams,
            config={"team_count": 8, "seeded": True, "default_games": 3},
        )
        blueprint = ensure_multi_elim_config(db, stage)
        config = dict(stage.config or {})
        wave_slots = _current_wave_slots(blueprint, config)
        live = _live_two_team_slots(stage, wave_slots)
        assert live, wave_slots
        state = _me_state(config)
        unused = list(state.get("compact_unused_slots") or [])
        unused.append(live[0])
        state["compact_unused_slots"] = unused
        _save_stage_config(stage, config)
        db.commit()
        db.refresh(stage)
        config = stage.config or {}
        assert _wave_complete(blueprint, config, wave_slots) is False
        assert is_stage_round_complete(db, stage) is False
    finally:
        db.close()


def test_next_round_finishes_multi_elim_best_of_three_wave() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 8)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 DE Best of 3",
            fmt="double_elim",
            teams=teams,
            config={"team_count": 8, "seeded": True, "default_games": 3},
        )
        start_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        start_slots = _starting_wave_slots(stage)
        live = _live_two_team_slots(stage, start_slots)
        assert len(live) >= 2

        first = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert int(first.get("games") or 0) > 0
        assert is_stage_round_complete(db, stage) is False
        still_open = [
            slot
            for slot in live
            if slot not in (((stage.config or {}).get("me_state") or {}).get("slot_winners") or {})
        ]
        assert still_open, "best-of-3 wave should still have undecided series after one slate"

        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        for slot in live:
            assert slot in winners, f"{slot} still undecided after next_round: {result}"
            assert _pending_slot_games(db, stage.id, slot) == 0
        next_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        if next_wave > start_wave and stage.status != "complete":
            later_slots = _starting_wave_slots(stage)
            later_live = _live_two_team_slots(stage, later_slots)
            later_winners = [slot for slot in later_live if slot in winners]
            assert len(later_winners) < len(later_live) or not later_live
        assert result["message"] == "Advanced to next tournament round."
        assert result["steps_advanced"] >= 1
    finally:
        db.close()


def test_next_round_does_not_stop_after_one_series_game_slate() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 8)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 DE One Slate",
            fmt="double_elim",
            teams=teams,
            config={"team_count": 8, "seeded": True, "default_games": 3},
        )
        start_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        live = _live_two_team_slots(stage, _starting_wave_slots(stage))
        first = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert int(first.get("games") or 0) > 0
        assert is_stage_round_complete(db, stage) is False

        state = db.get(CurrentSeasonState, 1)
        assert _is_at_next_round_complete(
            db,
            state,
            stage.id,
            start_bracket_round=stage.current_bracket_round or 1,
            start_wave_index=start_wave,
        ) is False

        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        assert result["message"] != "Current tournament round is already complete."
        assert result["steps_advanced"] > 0
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        for slot in live:
            assert slot in winners
    finally:
        db.close()


def test_wave_index_bump_is_not_done_while_starting_series_remain() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 8)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 Premature Wave Bump",
            fmt="double_elim",
            teams=teams,
            config={"team_count": 8, "seeded": True, "default_games": 3},
        )
        start_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        live = _live_two_team_slots(stage, _starting_wave_slots(stage))
        simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        config = dict(stage.config or {})
        me_state = dict(config.get("me_state") or {})
        me_state["current_wave_index"] = start_wave + 1
        config["me_state"] = me_state
        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)

        state = db.get(CurrentSeasonState, 1)
        assert _is_at_next_round_complete(
            db,
            state,
            stage.id,
            start_bracket_round=1,
            start_wave_index=start_wave,
        ) is False

        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        assert result["message"] != "Current tournament round is already complete."
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        for slot in live:
            assert slot in winners, f"{slot} unfinished after premature wave bump: {result}"
    finally:
        db.close()


def test_classic_bracket_next_round_finishes_best_of_three() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 Classic Bo3",
            fmt="single_elim",
            teams=teams,
            config={
                "team_count": 4,
                "seeded": True,
                "rounds": [{"round": 1, "games": 3}, {"round": 2, "games": 1}],
            },
        )
        first = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert first.get("round_complete") is False
        assert (stage.current_bracket_round or 1) == 1
        assert is_stage_round_complete(db, stage) is False

        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        round_one = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.round_number == 1,
                )
            )
        )
        assert round_one
        for row in round_one:
            game = db.get(Game, row.game_id)
            assert game is not None and game.status == "final"
        series_wins = (stage.config or {}).get("series_wins") or {}
        for slot, wins in series_wins.items():
            if str(slot).startswith("R1-M"):
                assert max(wins.values()) >= 2
        round_two = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.round_number == 2,
                )
            )
        )
        finals = 0
        for row in round_two:
            game = db.get(Game, row.game_id)
            if game is not None and game.status == "final":
                finals += 1
        assert finals == 0
        assert result["message"] == "Advanced to next tournament round."
    finally:
        db.close()


def test_pool_next_round_finishes_current_pool_round() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 4)
        _tournament, stage = _make_pool_cup(db, teams)
        start_round = stage.current_bracket_round or 1
        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        round_games = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.round_number == start_round,
                )
            )
        )
        assert round_games
        for row in round_games:
            game = db.get(Game, row.game_id)
            assert game is not None and game.status == "final"
        if stage.status != "complete":
            assert (stage.current_bracket_round or 1) > start_round
            next_games = list(
                db.scalars(
                    select(TournamentGame).where(
                        TournamentGame.stage_id == stage.id,
                        TournamentGame.round_number == start_round + 1,
                    )
                )
            )
            for row in next_games:
                game = db.get(Game, row.game_id)
                assert game is None or game.status != "final"
        assert result["message"] == "Advanced to next tournament round."
    finally:
        db.close()


def test_gold_cup_compact_next_round_finishes_opening_wave() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 32)
        state = db.get(CurrentSeasonState, 1)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-566 Gold Cup Compact",
                "type": "league_cup",
                "team_source": "club",
                "season": state.season,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Gold Cup Bracket",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 32,
                            "seeded": True,
                            "default_games": 3,
                            "winners_seeds": 8,
                            "middle_seeds": 8,
                            "play_in_byes": 8,
                            "entry_by_finish": {
                                "1": "winners",
                                "2": "middle",
                                "3": "losers",
                                "4": "losers",
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": False,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.flush()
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
        db.flush()
        initialize_stage(db, stage.id)
        _activate_only_tournament(db, tournament)
        db.commit()
        db.refresh(stage)

        start_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        live = _live_two_team_slots(stage, _starting_wave_slots(stage))
        assert live
        first = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert int(first.get("games") or 0) > 0
        assert is_stage_round_complete(db, stage) is False

        result = advance_to_season_milestone(db, "next_round")
        db.commit()
        db.refresh(stage)
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        for slot in live:
            assert slot in winners, f"Gold Cup {slot} unfinished: {result}"
        next_wave = int(((stage.config or {}).get("me_state") or {}).get("current_wave_index", 0))
        if next_wave > start_wave:
            later_live = _live_two_team_slots(stage, _starting_wave_slots(stage))
            later_done = [slot for slot in later_live if slot in winners]
            assert not later_live or len(later_done) < len(later_live)
        assert result["message"] == "Advanced to next tournament round."
    finally:
        db.close()


def test_next_event_still_plays_one_series_game_slate() -> None:
    reset_database()
    db = SessionLocal()
    try:
        teams = _club_teams(db, 8)
        _tournament, stage = _make_stage_cup(
            db,
            name="SIM-566 Next Event Slate",
            fmt="double_elim",
            teams=teams,
            config={"team_count": 8, "seeded": True, "default_games": 3},
        )
        live = _live_two_team_slots(stage, _starting_wave_slots(stage))
        payload = advance_next_event(db)
        db.commit()
        db.refresh(stage)
        details = payload.get("details") or {}
        assert int(details.get("games") or 0) > 0
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        undecided = [slot for slot in live if slot not in winners]
        assert undecided, "Next Event should leave best-of-3 series unfinished after one slate"
        for slot in live:
            assert _slot_game_count(db, stage.id, slot) <= 1
        assert is_stage_round_complete(db, stage) is False
    finally:
        db.close()
